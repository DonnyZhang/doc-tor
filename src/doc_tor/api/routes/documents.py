"""Document ingestion, upload, listing, retrieval, and deletion routes."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote, urlparse

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from doc_tor.api.drive_helpers import (
    extract_drive_headers,
    map_drive_http_error,
    reject_linkml_artifact_if_needed,
    require_drive_folder,
    require_drive_token,
)
from doc_tor.drive.staging import sanitize_utf8_filename
from doc_tor.ingestion.markdown_normalizer import (
    build_document_markdown_export,
    normalize_to_markdown,
    safe_http_url,
)
from doc_tor.ingestion.url_loader import (
    GDRIVE_FILE_ID_RE,
    GDRIVE_IMAGE_URI_RE,
    UrlFetchError,
    canonicalize_x_url,
    clean_url,
    extract_wechat_article_from_html,
    extract_x_article_from_html,
    extract_x_payload_to_markdown,
    is_x_domain_url,
    parse_wechat_article_url,
)
from doc_tor.models.document import Document, DocumentFormat
from doc_tor.pipeline import KnowledgeBase
from doc_tor.storage.gdrive import DriveSyncError

router = APIRouter(prefix="/documents", tags=["documents"])

_MAX_CAPTURED_HTML_BYTES = 16 * 1024 * 1024
_MAX_CAPTURED_PAYLOAD_BYTES = _MAX_CAPTURED_HTML_BYTES
_ALLOWED_CAPTURED_IMAGE_MIMES: frozenset[str] = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "image/avif",
    }
)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(((?:[^\s()]+|\([^\s()]*\))+)\)")

_FORMAT_EXTENSIONS: dict[str, str] = {
    "markdown": ".md",
    "text": ".txt",
    "html": ".html",
    "json": ".json",
    "csv": ".csv",
    "yaml": ".yaml",
    "python": ".py",
}


def _kb(request: Request) -> KnowledgeBase:
    return request.app.state.kb


def _drive_headers(request: Request) -> tuple[str | None, str, str]:
    return extract_drive_headers(request)


def _map_drive_http_error(exc: DriveSyncError) -> HTTPException:
    return map_drive_http_error(exc)


class TextIngestRequest(BaseModel):
    title: str
    content: str
    format: DocumentFormat = DocumentFormat.MARKDOWN
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] | None = None
    compile_wiki: bool = True
    save_to_drive: bool | None = None
    drive_folder_id: str | None = None
    drive_folder_name: str | None = None
    defer_ontology: bool = False


class UrlIngestRequest(BaseModel):
    url: str
    title: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] | None = None
    compile_wiki: bool = True
    save_to_drive: bool | None = None
    drive_folder_id: str | None = None
    drive_folder_name: str | None = None
    defer_ontology: bool = False


class CapturedImageAsset(BaseModel):
    """客户端已转存至 Google Drive 的正文图片资源元数据。"""

    model_config = ConfigDict(extra="forbid")

    original_url: str
    drive_file_id: str
    rel_path: str
    mime_type: str
    sha256: str = ""
    size_bytes: int = Field(default=0, ge=0)

    @field_validator("original_url")
    @classmethod
    def _validate_original_url(cls, value: str) -> str:
        safe = safe_http_url(value)
        if not safe:
            raise ValueError("图片原始地址必须为合法的 http 或 https 链接。")
        return safe

    @field_validator("drive_file_id")
    @classmethod
    def _validate_drive_file_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not GDRIVE_FILE_ID_RE.match(cleaned):
            raise ValueError("Google Drive 图片文件标识格式无效。")
        return cleaned

    @field_validator("rel_path")
    @classmethod
    def _validate_rel_path(cls, value: str) -> str:
        cleaned = value.strip().replace("\\", "/")
        if not cleaned or ".." in cleaned.split("/"):
            raise ValueError("图片相对路径无效。")
        return cleaned

    @field_validator("mime_type")
    @classmethod
    def _validate_mime_type(cls, value: str) -> str:
        base_mime = value.split(";", 1)[0].strip().lower()
        if base_mime not in _ALLOWED_CAPTURED_IMAGE_MIMES:
            raise ValueError("仅允许转存 PNG、JPEG、WEBP、GIF 或 AVIF 格式图片。")
        return base_mime


class CapturedIngestRequest(BaseModel):
    """客户端端侧采集并打包投递的统一入库请求模型（双源共用）。"""

    model_config = ConfigDict(extra="forbid")

    url: str
    final_url: str | None = None
    payload_kind: Literal["wechat_html", "x_fxtwitter_json", "x_html", "markdown"]
    html: str | None = None
    x_payload: dict[str, Any] | None = None
    markdown: str | None = None
    title: str | None = None
    author: str | None = None
    published_time: str | None = None
    tags: list[str] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    image_assets: list[CapturedImageAsset] = Field(default_factory=list)
    failed_image_urls: list[str] = Field(default_factory=list)
    compile_wiki: bool = True
    save_to_drive: bool | None = None
    drive_folder_id: str | None = None
    drive_folder_name: str | None = None
    defer_ontology: bool = True

    @model_validator(mode="after")
    def _validate_payload_integrity(self) -> CapturedIngestRequest:
        cleaned_url = clean_url(self.url)
        if not safe_http_url(cleaned_url):
            raise ValueError("来源地址必须为合法的 http 或 https 链接。")
        self.url = cleaned_url

        if self.final_url is not None:
            cleaned_final = clean_url(self.final_url)
            if cleaned_final and not safe_http_url(cleaned_final):
                raise ValueError("跳转后最终地址必须为合法的 http 或 https 链接。")
            self.final_url = cleaned_final or None

        if self.payload_kind in {"wechat_html", "x_html"}:
            if not self.html or not self.html.strip():
                raise ValueError("当前载荷类型必须提供非空的网页内容。")
            if len(self.html.encode("utf-8")) > _MAX_CAPTURED_HTML_BYTES:
                raise ValueError("网页内容体积超过 16 MiB 上限。")
            if self.x_payload is not None or self.markdown is not None:
                raise ValueError("网页载荷类型不得同时携带结构化数据或正文文本。")
        elif self.payload_kind == "x_fxtwitter_json":
            if not isinstance(self.x_payload, dict) or not self.x_payload:
                raise ValueError("当前载荷类型必须提供非空的结构化数据对象。")
            serialized_x = json.dumps(self.x_payload, ensure_ascii=False, separators=(",", ":"))
            if len(serialized_x.encode("utf-8")) > _MAX_CAPTURED_PAYLOAD_BYTES:
                raise ValueError("结构化数据体积超过 16 MiB 上限。")
            if self.html is not None or self.markdown is not None:
                raise ValueError("结构化载荷类型不得同时携带网页内容或正文文本。")
        elif self.payload_kind == "markdown":
            if not self.markdown or not self.markdown.strip():
                raise ValueError("当前载荷类型必须提供非空的正文内容。")
            if len(self.markdown.encode("utf-8")) > _MAX_CAPTURED_PAYLOAD_BYTES:
                raise ValueError("正文内容体积超过 16 MiB 上限。")
            if self.html is not None or self.x_payload is not None:
                raise ValueError("正文载荷类型不得同时携带网页内容或结构化数据。")

        candidate_urls = [u for u in (self.final_url, self.url) if u]
        if self.payload_kind == "wechat_html" and not any(
            parse_wechat_article_url(u) is not None for u in candidate_urls
        ):
            raise ValueError("微信公众号网页载荷的来源地址必须为有效的公众号文章链接。")
        if self.payload_kind in {"x_fxtwitter_json", "x_html"} and not any(
            is_x_domain_url(u) for u in candidate_urls
        ):
            raise ValueError("X 载荷的来源地址必须为有效的 X 或 Twitter 域名链接。")

        return self


def _build_captured_image_mapper(
    image_assets: list[CapturedImageAsset],
) -> tuple[dict[str, str], Any]:
    """构建原始图片地址到 gdrive://file/<id> 的归一化索引与安全映射函数。"""
    lookup: dict[str, str] = {}

    def _register(raw_url: str, target_uri: str) -> None:
        if not raw_url:
            return
        candidates = {raw_url.strip()}
        unescaped = html.unescape(raw_url.strip())
        candidates.add(unescaped)
        cleaned = clean_url(unescaped)
        if cleaned:
            candidates.add(cleaned)
        for cand in list(candidates):
            if cand.startswith("//"):
                candidates.add(f"https:{cand}")
            elif cand.startswith("http://"):
                candidates.add("https://" + cand[len("http://") :])
        for cand in candidates:
            if cand and cand not in lookup:
                lookup[cand] = target_uri

    for asset in image_assets:
        uri = f"gdrive://file/{asset.drive_file_id}"
        if GDRIVE_IMAGE_URI_RE.match(uri):
            _register(asset.original_url, uri)

    def _mapper(raw_url: str) -> str:
        candidate = (raw_url or "").strip()
        if candidate in lookup:
            return lookup[candidate]
        unescaped = html.unescape(candidate)
        if unescaped in lookup:
            return lookup[unescaped]
        cleaned = clean_url(unescaped)
        if cleaned in lookup:
            return lookup[cleaned]
        if cleaned.startswith("http://"):
            https_variant = "https://" + cleaned[len("http://") :]
            if https_variant in lookup:
                return lookup[https_variant]
        return candidate

    return lookup, _mapper


def _rewrite_markdown_images(markdown: str, mapper: Any) -> str:
    """将 Markdown 正文中已转存的图片链接统一改写为 gdrive://file/<id>。"""

    def _replace(match: re.Match[str]) -> str:
        alt = match.group(1)
        raw_target = match.group(2)
        decoded_target = raw_target.replace("%28", "(").replace("%29", ")")
        mapped = (mapper(decoded_target) or "").strip()
        if GDRIVE_IMAGE_URI_RE.match(mapped):
            return f"![{alt}]({mapped})"
        return match.group(0)

    return _MD_IMAGE_RE.sub(_replace, markdown)


async def _upload_markdown_and_ingest_to_drive(
    kb: KnowledgeBase,
    *,
    drive_token: str,
    target_folder_id: str,
    target_folder_name: str,
    resolved_title: str,
    markdown: str,
    source_path: str,
    combined_meta: dict[str, Any],
    compile_wiki: bool,
    defer_ontology: bool,
    forced_doc_id: str | None = None,
) -> dict[str, Any]:
    """共享助手：导出规范化 Markdown，上传至 Google Drive，并写入本地知识库索引。"""
    canonical_md = build_document_markdown_export(
        title=resolved_title,
        markdown=markdown,
        metadata=combined_meta,
        fmt="markdown",
    )
    filename = sanitize_utf8_filename(resolved_title, ext=".md")
    try:
        remote, watch = await run_in_threadpool(
            kb.drive.stage_temp_file_and_upload_to_drive,
            access_token=drive_token,
            folder_id=target_folder_id,
            folder_name=target_folder_name,
            filename=filename,
            data=canonical_md.encode("utf-8"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except DriveSyncError as exc:
        raise _map_drive_http_error(exc) from exc

    combined_meta.update(
        {
            "storage_backend": "google_drive_api",
            "drive_file_id": remote.remote_file_id,
            "drive_folder_id": target_folder_id,
            "drive_folder_name": watch.name,
            "drive_watch_id": watch.id,
            "drive_rel_path": remote.rel_path,
            "drive_web_view_link": remote.web_view_link,
            "drive_checksum": remote.checksum,
            "drive_mime_type": remote.mime_type,
        }
    )
    ingest_kwargs: dict[str, Any] = {
        "content": markdown,
        "title": resolved_title,
        "fmt": DocumentFormat.MARKDOWN,
        "source_path": source_path,
        "metadata": combined_meta,
        "compile_wiki": compile_wiki,
    }
    if defer_ontology:
        ingest_kwargs["defer_ontology"] = True
    if forced_doc_id:
        ingest_kwargs["forced_doc_id"] = forced_doc_id
    res = await run_in_threadpool(kb.ingest_text, **ingest_kwargs)
    doc_id = str(res.get("document_id") or "")
    if doc_id:
        await run_in_threadpool(
            kb.drive.mark_uploaded_item_processed,
            watch,
            remote,
            document_id=doc_id,
            ingest_res=res,
        )
    res["drive_file"] = remote.model_dump(mode="json")
    res["drive_sync"] = {
        "uploaded": True,
        "folder_id": target_folder_id,
        "folder_name": watch.name,
        "file_id": remote.remote_file_id,
        "filename": remote.name,
        "temp_file_deleted": True,
    }
    return res


def _normalize_tags(tags: list[str]) -> list[str]:
    """Trim, drop empty entries, and deduplicate tags case-insensitively preserving order."""
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in tags:
        cleaned = str(raw).strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            normalized.append(cleaned)
    return normalized


def _merge_ingest_metadata(
    metadata: dict[str, Any],
    tags: list[str] | None,
) -> dict[str, Any]:
    """Merge optional top-level tags into metadata['tags'], normalized and deduplicated."""
    merged = dict(metadata)
    raw_meta_tags = merged.get("tags")
    combined: list[str] = []
    has_tags_input = False
    if isinstance(raw_meta_tags, list):
        combined.extend(str(t) for t in raw_meta_tags)
        has_tags_input = True
    elif isinstance(raw_meta_tags, str):
        combined.extend(raw_meta_tags.split(","))
        has_tags_input = True
    if tags is not None:
        combined.extend(tags)
        has_tags_input = True
    if has_tags_input:
        normalized = _normalize_tags(combined)
        if normalized:
            merged["tags"] = normalized
        elif "tags" in merged:
            merged["tags"] = []
    return merged


@router.post("/ingest")
async def ingest_text(payload: TextIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (payload.drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (payload.drive_folder_name or hdr_folder_name or "").strip()

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )

    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)
        if payload.format in {DocumentFormat.MARKDOWN, DocumentFormat.TEXT}:
            filename = sanitize_utf8_filename(payload.title, ext=".md")
            canonical_md = build_document_markdown_export(
                title=payload.title,
                markdown=payload.content,
                metadata=merged_metadata,
                fmt=payload.format.value,
            )
            data_bytes = canonical_md.encode("utf-8")
        else:
            ext = _FORMAT_EXTENSIONS.get(payload.format.value, ".md")
            filename = sanitize_utf8_filename(payload.title, ext=ext)
            data_bytes = payload.content.encode("utf-8")
        try:
            remote, watch = await run_in_threadpool(
                kb.drive.stage_temp_file_and_upload_to_drive,
                access_token=drive_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=filename,
                data=data_bytes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        merged_metadata.update(
            {
                "storage_backend": "google_drive_api",
                "drive_file_id": remote.remote_file_id,
                "drive_folder_id": target_folder_id,
                "drive_folder_name": watch.name,
                "drive_watch_id": watch.id,
                "drive_rel_path": remote.rel_path,
                "drive_web_view_link": remote.web_view_link,
                "drive_checksum": remote.checksum,
                "drive_mime_type": remote.mime_type,
            }
        )
        source_path = f"gdrive://{watch.id}/{remote.remote_file_id}"
        ingest_kwargs: dict[str, Any] = {
            "content": payload.content,
            "title": payload.title,
            "fmt": payload.format,
            "source_path": source_path,
            "metadata": merged_metadata,
            "compile_wiki": payload.compile_wiki,
        }
        if payload.defer_ontology:
            ingest_kwargs["defer_ontology"] = True
        res = await run_in_threadpool(kb.ingest_text, **ingest_kwargs)
        doc_id = str(res.get("document_id") or "")
        if doc_id:
            await run_in_threadpool(
                kb.drive.mark_uploaded_item_processed,
                watch,
                remote,
                document_id=doc_id,
                ingest_res=res,
            )
        res["drive_file"] = remote.model_dump(mode="json")
        res["drive_sync"] = {
            "uploaded": True,
            "folder_id": target_folder_id,
            "folder_name": watch.name,
            "file_id": remote.remote_file_id,
            "filename": remote.name,
            "temp_file_deleted": True,
        }
        return res

    plain_kwargs: dict[str, Any] = {
        "content": payload.content,
        "title": payload.title,
        "fmt": payload.format,
        "metadata": merged_metadata,
        "compile_wiki": payload.compile_wiki,
    }
    if payload.defer_ontology:
        plain_kwargs["defer_ontology"] = True
    return await run_in_threadpool(kb.ingest_text, **plain_kwargs)


@router.post("/ingest-url")
async def ingest_url(payload: UrlIngestRequest, request: Request) -> dict[str, Any]:
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (payload.drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (payload.drive_folder_name or hdr_folder_name or "").strip()

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )
    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)
        try:
            fetched_title, markdown, fetch_meta = await run_in_threadpool(
                kb.url_loader.fetch, payload.url
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except UrlFetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        resolved_title = (payload.title or "").strip() or fetched_title
        combined_meta = {**fetch_meta, **merged_metadata}
        fetch_tags = fetch_meta.get("tags") if isinstance(fetch_meta.get("tags"), list) else []
        user_tags = (
            merged_metadata.get("tags") if isinstance(merged_metadata.get("tags"), list) else []
        )
        all_tags = _normalize_tags([*fetch_tags, *user_tags])
        if all_tags:
            combined_meta["tags"] = all_tags
        canonical_source_url = str(fetch_meta.get("source_url") or "").strip() or payload.url
        combined_meta["source_url"] = canonical_source_url

        return await _upload_markdown_and_ingest_to_drive(
            kb,
            drive_token=drive_token,
            target_folder_id=target_folder_id,
            target_folder_name=target_folder_name,
            resolved_title=resolved_title,
            markdown=markdown,
            source_path=canonical_source_url,
            combined_meta=combined_meta,
            compile_wiki=payload.compile_wiki,
            defer_ontology=payload.defer_ontology,
        )

    url_kwargs: dict[str, Any] = {
        "url": payload.url,
        "title": payload.title,
        "metadata": merged_metadata,
        "compile_wiki": payload.compile_wiki,
    }
    if payload.defer_ontology:
        url_kwargs["defer_ontology"] = True
    try:
        return await run_in_threadpool(kb.ingest_url, **url_kwargs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UrlFetchError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/ingest-captured")
async def ingest_captured(payload: CapturedIngestRequest, request: Request) -> dict[str, Any]:
    """接收移动端采集并打包的微信或 X 完整内容，零外网抓取完成纯解析与入库。"""
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (payload.drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (payload.drive_folder_name or hdr_folder_name or "").strip()

    should_save_drive = (
        payload.save_to_drive
        if payload.save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )
    drive_token = ""
    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)

    _, image_mapper = _build_captured_image_mapper(payload.image_assets)
    effective_url = payload.final_url or payload.url
    parsed_title = ""
    markdown = ""
    parse_meta: dict[str, Any] = {}
    canonical_url = effective_url

    if payload.payload_kind == "wechat_html":
        wx_info = parse_wechat_article_url(effective_url) or parse_wechat_article_url(payload.url)
        assert wx_info is not None
        canonical_url = wx_info[1]
        diag: dict[str, Any] = {}
        try:
            extracted = extract_wechat_article_from_html(
                payload.html or "",
                final_url=effective_url,
                canonical_url=canonical_url,
                diag=diag,
                image_url_mapper=image_mapper,
            )
        except UrlFetchError as exc:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "wechat_article_deleted",
                    "message": "该文章已被删除或暂不可访问，无法完成收录",
                },
            ) from exc
        if extracted is None:
            reason = str(diag.get("reason") or "")
            if reason in {"captcha_url", "captcha_text"}:
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "wechat_captcha_required",
                        "message": "微信需要短暂安全验证，请在下方页面完成验证后自动继续收录",
                    },
                )
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "wechat_content_unparsed",
                    "message": "未能从提交的网页中提取出有效正文内容，请重新加载后再试。",
                },
            )
        parsed_title, markdown, parse_meta = extracted
        parse_meta["fetcher"] = "wechat-client-html"
        parse_meta["content_kind"] = "wechat_article"
        canonical_url = str(parse_meta.get("source_url") or canonical_url).strip() or canonical_url
        wx_tags = parse_meta.get("tags") if isinstance(parse_meta.get("tags"), list) else []
        parse_meta["tags"] = _normalize_tags([*wx_tags, "wechat-article"])

    elif payload.payload_kind == "x_fxtwitter_json":
        canonical_url = canonicalize_x_url(effective_url)
        if not is_x_domain_url(canonical_url):
            canonical_url = canonicalize_x_url(payload.url)
        extracted = extract_x_payload_to_markdown(
            payload.x_payload or {},
            canonical_url=canonical_url,
            image_url_mapper=image_mapper,
            fetcher="x-client-json",
        )
        if extracted is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "x_payload_unparsed",
                    "message": "未能从提交的 X 内容中提取出有效正文，请重新获取后再试。",
                },
            )
        parsed_title, markdown, parse_meta = extracted
        parse_meta["fetcher"] = "x-client-json"
        canonical_url = str(parse_meta.get("source_url") or canonical_url).strip() or canonical_url

    elif payload.payload_kind == "x_html":
        canonical_url = canonicalize_x_url(effective_url)
        if not is_x_domain_url(canonical_url):
            canonical_url = canonicalize_x_url(payload.url)
        diag = {}
        extracted = extract_x_article_from_html(
            payload.html or "",
            final_url=effective_url,
            canonical_url=canonical_url,
            diag=diag,
            image_url_mapper=image_mapper,
        )
        if extracted is None:
            reason = str(diag.get("reason") or "")
            if reason == "x_login_wall":
                raise HTTPException(
                    status_code=422,
                    detail={
                        "code": "x_login_wall_required",
                        "message": (
                            "该 X 文章需要在页面中完成加载或登录，"
                            "请在下方页面打开正文后自动继续收录"
                        ),
                    },
                )
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "x_content_unparsed",
                    "message": "未能从提交的 X 页面中提取出有效正文内容，请重新加载后再试。",
                },
            )
        parsed_title, markdown, parse_meta = extracted
        parse_meta["fetcher"] = "x-client-html"
        canonical_url = str(parse_meta.get("source_url") or canonical_url).strip() or canonical_url

    else:
        if parse_wechat_article_url(effective_url) is not None:
            wx_info = parse_wechat_article_url(effective_url)
            canonical_url = wx_info[1] if wx_info else effective_url
        elif is_x_domain_url(effective_url):
            canonical_url = canonicalize_x_url(effective_url)
        else:
            canonical_url = effective_url
        rewritten = _rewrite_markdown_images(payload.markdown or "", image_mapper)
        parsed_host = urlparse(canonical_url).netloc or "Captured Note"
        parsed_title = (payload.title or "").strip() or parsed_host
        parse_meta = {
            "source_url": canonical_url,
            "fetcher": "client-markdown",
        }
        markdown = normalize_to_markdown(
            rewritten,
            title=parsed_title,
            fmt="markdown",
            metadata=parse_meta,
            ensure_heading=True,
        )

    resolved_title = (payload.title or "").strip() or parsed_title
    combined_meta = {**parse_meta, **merged_metadata}
    if payload.author and payload.author.strip():
        combined_meta["author"] = payload.author.strip()
    if payload.published_time and payload.published_time.strip():
        combined_meta["published_time"] = payload.published_time.strip()

    parse_tags = parse_meta.get("tags") if isinstance(parse_meta.get("tags"), list) else []
    user_tags = (
        merged_metadata.get("tags") if isinstance(merged_metadata.get("tags"), list) else []
    )
    all_tags = _normalize_tags([*parse_tags, *user_tags])
    if all_tags:
        combined_meta["tags"] = all_tags

    images_saved = len(payload.image_assets)
    images_failed = len([u for u in payload.failed_image_urls if str(u).strip()])
    combined_meta["source_url"] = canonical_url
    combined_meta["image_assets"] = [
        {
            "drive_file_id": asset.drive_file_id,
            "rel_path": asset.rel_path,
            "sha256": asset.sha256,
            "mime_type": asset.mime_type,
        }
        for asset in payload.image_assets
    ]
    combined_meta["images_saved"] = images_saved
    combined_meta["images_failed"] = images_failed

    if payload.title or payload.author or payload.published_time:
        markdown = normalize_to_markdown(
            markdown,
            title=resolved_title,
            fmt="markdown",
            metadata=combined_meta,
            ensure_heading=True,
        )

    # 先计算规范化正文哈希并查重；命中且已同步 Drive 时直接短路跳过重复上传。
    preview_parsed = kb.parser.parse_text(
        content=markdown,
        title=resolved_title,
        fmt=DocumentFormat.MARKDOWN,
        source_path=canonical_url,
        metadata=combined_meta,
    )
    existing = kb.db.get_document_by_hash(preview_parsed.content_hash)
    existing_drive_file_id = (
        str(existing.metadata.get("drive_file_id") or "").strip() if existing is not None else ""
    )

    if existing is not None and (not should_save_drive or existing_drive_file_id):
        dedup_kwargs: dict[str, Any] = {
            "content": markdown,
            "title": resolved_title,
            "fmt": DocumentFormat.MARKDOWN,
            "source_path": canonical_url,
            "metadata": combined_meta,
            "compile_wiki": payload.compile_wiki,
        }
        if payload.defer_ontology:
            dedup_kwargs["defer_ontology"] = True
        res = await run_in_threadpool(kb.ingest_text, **dedup_kwargs)
        if should_save_drive:
            res["drive_sync"] = {
                "uploaded": False,
                "reused": True,
                "folder_id": str(existing.metadata.get("drive_folder_id") or target_folder_id),
                "folder_name": str(
                    existing.metadata.get("drive_folder_name") or target_folder_name
                ),
                "file_id": existing_drive_file_id,
                "filename": str(existing.metadata.get("drive_rel_path") or ""),
                "temp_file_deleted": True,
            }
        res["images_saved"] = images_saved
        res["images_failed"] = images_failed
        res["canonical_url"] = canonical_url
        return res

    if should_save_drive:
        forced_doc_id = existing.id if existing is not None and not existing_drive_file_id else None
        res = await _upload_markdown_and_ingest_to_drive(
            kb,
            drive_token=drive_token,
            target_folder_id=target_folder_id,
            target_folder_name=target_folder_name,
            resolved_title=resolved_title,
            markdown=markdown,
            source_path=canonical_url,
            combined_meta=combined_meta,
            compile_wiki=payload.compile_wiki,
            defer_ontology=payload.defer_ontology,
            forced_doc_id=forced_doc_id,
        )
        res["images_saved"] = images_saved
        res["images_failed"] = images_failed
        res["canonical_url"] = canonical_url
        return res

    local_kwargs: dict[str, Any] = {
        "content": markdown,
        "title": resolved_title,
        "fmt": DocumentFormat.MARKDOWN,
        "source_path": canonical_url,
        "metadata": combined_meta,
        "compile_wiki": payload.compile_wiki,
    }
    if payload.defer_ontology:
        local_kwargs["defer_ontology"] = True
    res = await run_in_threadpool(kb.ingest_text, **local_kwargs)
    res["images_saved"] = images_saved
    res["images_failed"] = images_failed
    res["canonical_url"] = canonical_url
    return res


class UpdateDocumentRequest(BaseModel):
    title: str | None = None
    tags: list[str] | None = None
    metadata: dict[str, Any] | None = None


@router.post("/upload")
async def upload_document(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    compile_wiki: bool = Form(True),
    tags: str = Form(""),
    save_to_drive: bool | None = Form(None),
    drive_folder_id: str = Form(""),
    drive_folder_name: str = Form(""),
    defer_ontology: bool = Form(False),
) -> dict[str, Any]:
    kb = _kb(request)
    max_bytes = kb.settings.max_upload_bytes
    chunk_size = 64 * 1024
    chunks: list[bytes] = []
    total = 0
    while True:
        remaining = max_bytes + 1 - total
        chunk = await file.read(min(chunk_size, remaining))
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Upload exceeds maximum allowed size of {max_bytes} bytes.",
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    filename = file.filename or "uploaded.txt"
    # Reject LinkML YAML artifacts before uploading to Drive or ingesting as raw text.
    reject_linkml_artifact_if_needed(filename, data)
    parsed_tags = _normalize_tags(tags.split(",")) if tags else []
    extra_metadata: dict[str, Any] = {"tags": parsed_tags} if parsed_tags else {}

    hdr_token, hdr_folder_id, hdr_folder_name = _drive_headers(request)
    target_folder_id = (drive_folder_id or hdr_folder_id or "").strip()
    target_folder_name = (drive_folder_name or hdr_folder_name or "").strip()

    should_save_drive = (
        save_to_drive
        if save_to_drive is not None
        else bool(hdr_token and target_folder_id)
    )

    remote_file = None
    bound_watch = None
    source_path: str | None = None

    if should_save_drive:
        drive_token = require_drive_token(hdr_token)
        target_folder_id = require_drive_folder(target_folder_id)
        safe_upload_name = sanitize_utf8_filename(filename, ext="")
        try:
            remote_file, bound_watch = await run_in_threadpool(
                kb.drive.stage_temp_file_and_upload_to_drive,
                access_token=drive_token,
                folder_id=target_folder_id,
                folder_name=target_folder_name,
                filename=safe_upload_name,
                data=data,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

        extra_metadata.update(
            {
                "storage_backend": "google_drive_api",
                "drive_file_id": remote_file.remote_file_id,
                "drive_folder_id": target_folder_id,
                "drive_folder_name": bound_watch.name,
                "drive_watch_id": bound_watch.id,
                "drive_rel_path": remote_file.rel_path,
                "drive_web_view_link": remote_file.web_view_link,
                "drive_checksum": remote_file.checksum,
                "drive_mime_type": remote_file.mime_type,
            }
        )
        source_path = f"gdrive://{bound_watch.id}/{remote_file.remote_file_id}"

    bytes_kwargs: dict[str, Any] = {
        "data": data,
        "filename": filename,
        "compile_wiki": compile_wiki,
        "metadata": extra_metadata or None,
        "source_path": source_path,
    }
    if defer_ontology:
        bytes_kwargs["defer_ontology"] = True
    try:
        res = await run_in_threadpool(kb.ingest_bytes, **bytes_kwargs)
    except ImportError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc

    if remote_file is not None and bound_watch is not None:
        doc_id = str(res.get("document_id") or "")
        if doc_id:
            await run_in_threadpool(
                kb.drive.mark_uploaded_item_processed,
                bound_watch,
                remote_file,
                document_id=doc_id,
                ingest_res=res,
            )
        res["drive_file"] = remote_file.model_dump(mode="json")
        res["drive_sync"] = {
            "uploaded": True,
            "folder_id": target_folder_id,
            "folder_name": bound_watch.name,
            "file_id": remote_file.remote_file_id,
            "filename": remote_file.name,
            "temp_file_deleted": True,
        }

    return res


@router.get("", response_model=list[Document])
def list_documents(request: Request, tag: str | None = None) -> list[Document]:
    docs = _kb(request).db.list_documents()
    if tag is None or not tag.strip():
        return docs
    target = tag.strip().lower()
    filtered: list[Document] = []
    for doc in docs:
        doc_tags = doc.metadata.get("tags")
        if isinstance(doc_tags, list) and any(
            isinstance(t, str) and t.strip().lower() == target for t in doc_tags
        ):
            filtered.append(doc)
    return filtered


@router.get("/tags")
def list_document_tags(request: Request) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    canonical: dict[str, str] = {}
    for doc in _kb(request).db.list_documents():
        doc_tags = doc.metadata.get("tags")
        if not isinstance(doc_tags, list):
            continue
        seen_in_doc: set[str] = set()
        for raw in doc_tags:
            if not isinstance(raw, str):
                continue
            cleaned = raw.strip()
            if not cleaned:
                continue
            key = cleaned.lower()
            if key in seen_in_doc:
                continue
            seen_in_doc.add(key)
            canonical.setdefault(key, cleaned)
            counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], canonical[item[0]].lower()))
    return [{"tag": canonical[key], "count": count} for key, count in ranked]


@router.get("/runs/recent")
def list_recent_processing_runs(
    request: Request,
    status: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    bounded_limit = max(1, min(limit, 200))
    return _kb(request).db.list_processing_runs(status=status, limit=bounded_limit)


@router.get("/runs/{run_id}")
def get_processing_run_detail(
    run_id: str,
    request: Request,
    stage: str | None = None,
    level: str | None = None,
) -> dict[str, Any]:
    run = _kb(request).db.get_processing_run(run_id, stage=stage, level=level)
    if run is None:
        raise HTTPException(status_code=404, detail="Processing run not found")
    return run


@router.get("/{doc_id}", response_model=Document)
def get_document(doc_id: str, request: Request) -> Document:
    doc = _kb(request).db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/{doc_id}/markdown")
def get_document_markdown(
    doc_id: str,
    request: Request,
    download: bool = Query(default=False),
) -> Response:
    """Return canonical normalized Markdown for a document (inline or as .md download)."""
    doc = _kb(request).db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    markdown = build_document_markdown_export(
        title=doc.title,
        markdown=doc.markdown,
        metadata=doc.metadata,
        fmt=doc.format.value,
    )
    headers: dict[str, str] = {}
    if download:
        safe_name = sanitize_utf8_filename(doc.title, ext=".md")
        encoded = quote(safe_name)
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{encoded}"
    return Response(
        content=markdown,
        media_type="text/markdown; charset=utf-8",
        headers=headers,
    )


@router.get("/{doc_id}/logs")
def get_document_processing_logs(
    doc_id: str,
    request: Request,
    run_id: str | None = None,
    stage: str | None = None,
    level: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    kb = _kb(request)
    if run_id:
        run = kb.db.get_processing_run(run_id, stage=stage, level=level)
        if run is None or run.get("document_id") != doc_id:
            raise HTTPException(status_code=404, detail="Processing run not found")
        return {"document_id": doc_id, "runs": [run]}

    bounded_limit = max(1, min(limit, 100))
    runs = kb.db.list_document_processing_runs(
        doc_id,
        stage=stage,
        level=level,
        limit=bounded_limit,
    )
    if not runs and kb.db.get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"document_id": doc_id, "runs": runs}


@router.post("/dissect")
def dissect_document_text(payload: TextIngestRequest, request: Request) -> dict[str, Any]:
    """Ingest raw text and return entities+properties, link states, rules & constraints."""
    kb = _kb(request)
    merged_metadata = _merge_ingest_metadata(payload.metadata, payload.tags)
    dissection = kb.dissect_text(
        content=payload.content,
        title=payload.title,
        fmt=payload.format,
        metadata=merged_metadata,
        compile_wiki=payload.compile_wiki,
    )
    return dissection.model_dump(mode="json")


@router.get("/{doc_id}/dissection")
def get_document_dissection(doc_id: str, request: Request) -> dict[str, Any]:
    """Return stored entities+properties, link states, rules, and constraints for a document."""
    dissection = _kb(request).get_document_dissection(doc_id)
    if dissection is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return dissection.model_dump(mode="json")


@router.get("/{doc_id}/evaluate")
def evaluate_document_compliance(
    doc_id: str,
    request: Request,
    warning_headroom_pct: float = 10.0,
) -> dict[str, Any]:
    """Evaluate dissected constraints against observed entity properties for a document."""
    report = _kb(request).evaluate_compliance(
        document_id=doc_id,
        warning_headroom_pct=warning_headroom_pct,
    )
    if report is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return report.model_dump(mode="json")


@router.get("/{doc_id}/linkml")
def get_document_linkml(
    doc_id: str,
    request: Request,
    download: str | None = Query(
        default=None,
        description="Set 'schema' or 'data' to download raw YAML directly.",
    ),
) -> Any:
    """读取已从 Google Drive 同步并导入本地数据库的文档 LinkML 模型包。"""
    kb = _kb(request)
    if kb.db.get_document(doc_id) is None:
        raise HTTPException(status_code=404, detail="Document not found")
    built = kb.get_document_linkml(doc_id)
    if built is None:
        raise HTTPException(
            status_code=404,
            detail={
                "code": "linkml_not_imported",
                "message": "该文档尚未从 Google Drive 同步并导入合法的 LinkML 模型定义文件。",
            },
        )
    if download == "schema":
        return Response(
            content=built.yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{built.schema_name}.linkml.yaml"'
            },
        )
    if download == "data":
        return Response(
            content=built.data_yaml_text,
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{built.schema_name}.data.yaml"'
            },
        )
    return built.model_dump(mode="json")


@router.get("/{doc_id}/drive-download")
async def download_document_from_drive(doc_id: str, request: Request) -> Response:
    """Download the original stored document directly from Google Drive REST API v3."""
    kb = _kb(request)
    doc = kb.db.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    drive_file_id = str(doc.metadata.get("drive_file_id") or "").strip()
    if not drive_file_id:
        raise HTTPException(
            status_code=404,
            detail="Document is not backed by Google Drive storage.",
        )
    token, _, _ = _drive_headers(request)
    if not token:
        raise HTTPException(
            status_code=401,
            detail=(
                "Google Drive OAuth token required to download from Google Drive "
                "(请先授权 Google Drive 后再下载原件)."
            ),
        )
    try:
        data, filename, mime_type = await run_in_threadpool(
            kb.drive.download_user_storage_file,
            access_token=token,
            file_id=drive_file_id,
        )
    except DriveSyncError as exc:
        raise _map_drive_http_error(exc) from exc
    encoded = quote(filename)
    return Response(
        content=data,
        media_type=mime_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        },
    )


@router.patch("/{doc_id}", response_model=Document)
async def update_document(
    doc_id: str,
    payload: UpdateDocumentRequest,
    request: Request,
) -> Document:
    kb = _kb(request)
    existing = kb.db.get_document(doc_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Document not found")

    merged_meta: dict[str, Any] | None = None
    if payload.metadata is not None or payload.tags is not None:
        merged_meta = dict(existing.metadata)
        if payload.metadata is not None:
            merged_meta.update(payload.metadata)
            if "tags" in payload.metadata and isinstance(payload.metadata["tags"], list):
                merged_meta["tags"] = _normalize_tags(payload.metadata["tags"])
        if payload.tags is not None:
            merged_meta["tags"] = _normalize_tags(payload.tags)

    cleaned_title = payload.title.strip() if payload.title is not None else None
    if cleaned_title == "":
        raise HTTPException(status_code=400, detail="Document title cannot be empty.")

    drive_file_id = str(existing.metadata.get("drive_file_id") or "").strip()
    token, _, _ = _drive_headers(request)
    if cleaned_title and cleaned_title != existing.title and drive_file_id and token:
        prev_rel = str(existing.metadata.get("drive_rel_path") or "")
        orig_ext = Path(prev_rel).suffix if prev_rel else ""
        target_name = (
            cleaned_title
            if (not orig_ext or cleaned_title.lower().endswith(orig_ext.lower()))
            else f"{cleaned_title}{orig_ext}"
        )
        try:
            renamed = await run_in_threadpool(
                kb.drive.rename_user_storage_file,
                access_token=token,
                file_id=drive_file_id,
                new_name=target_name,
            )
            if merged_meta is None:
                merged_meta = dict(existing.metadata)
            merged_meta["drive_rel_path"] = renamed.get("name") or target_name
            if renamed.get("web_view_link"):
                merged_meta["drive_web_view_link"] = renamed["web_view_link"]
        except DriveSyncError:
            # Keep local metadata update resilient if Drive rename token expired
            pass

    updated = kb.db.update_document_metadata(
        doc_id,
        title=cleaned_title,
        metadata=merged_meta,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return updated


@router.delete("/{doc_id}")
async def delete_document(
    doc_id: str,
    request: Request,
    delete_from_drive: bool = Query(default=False),
) -> dict[str, Any]:
    kb = _kb(request)
    existing = kb.db.get_document(doc_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Document not found")

    drive_trashed = False
    drive_file_id = str(existing.metadata.get("drive_file_id") or "").strip()
    if delete_from_drive and drive_file_id:
        token, _, _ = _drive_headers(request)
        if not token:
            raise HTTPException(
                status_code=401,
                detail=(
                    "Google Drive OAuth token required to move file to Google Drive Trash "
                    "(请先授权 Google Drive 后再删除云端文件)."
                ),
            )
        try:
            await run_in_threadpool(
                kb.drive.trash_user_storage_file,
                access_token=token,
                file_id=drive_file_id,
                permanent=False,
            )
            drive_trashed = True
        except DriveSyncError as exc:
            raise _map_drive_http_error(exc) from exc

    deleted = await run_in_threadpool(kb.delete_document, doc_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found")
    return {
        "deleted": True,
        "document_id": doc_id,
        "drive_trashed": drive_trashed,
    }
