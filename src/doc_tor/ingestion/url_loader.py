"""URL ingestion loader backed by Jina Reader and no-login X/Twitter fallbacks."""

from __future__ import annotations

import html
import ipaddress
import re
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from doc_tor.ingestion.markdown_normalizer import (
    normalize_to_markdown,
    safe_http_url,
    strip_invisible_and_normalize_newlines,
)

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_DEFAULT_MAX_BYTES = 5 * 1024 * 1024
_H1_RE = re.compile(r"^#\s+(.+?)\s*#*\s*$")
_ENVELOPE_FIELDS = {
    "Title:": "title",
    "URL Source:": "jina_url_source",
    "Published Time:": "published_time",
}
_MARKDOWN_MARKER = "Markdown Content:"
_X_HOSTS = frozenset(
    {
        "x.com",
        "www.x.com",
        "mobile.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
        "fxtwitter.com",
        "www.fxtwitter.com",
        "fixupx.com",
        "www.fixupx.com",
        "vxtwitter.com",
        "www.vxtwitter.com",
        "twittpr.com",
    }
)
_X_STATUS_RE = re.compile(
    r"^/(?:i/web|[A-Za-z0-9_]{1,32})/status/(\d+)(?:/|$)", re.IGNORECASE
)
_X_ARTICLE_RE = re.compile(r"^/i/article/(\d+)(?:/|$)", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_TRAILING_URL_PUNCT = ".,;:!?)]}>）】》。，、！？；：\"'”’》〉」』"
_X_MIRROR_MAX_TIMEOUT = 15.0


class UrlFetchError(RuntimeError):
    """Raised when fetching a URL via Jina Reader fails."""


def _clean_url(url: str) -> str:
    """Remove invisible zero-width characters and trailing share punctuation from a URL."""
    cleaned = _ZERO_WIDTH_RE.sub("", url or "").strip()
    while cleaned:
        last = cleaned[-1]
        if last in ")]}":
            opener = {")": "(", "]": "[", "}": "{"}[last]
            if cleaned.count(last) > cleaned.count(opener):
                cleaned = cleaned[:-1]
                continue
            break
        if last in _TRAILING_URL_PUNCT:
            cleaned = cleaned[:-1]
            continue
        break
    return cleaned


def _is_disallowed_ip(hostname: str) -> bool:
    candidate = hostname.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(candidate)
    except ValueError:
        return False
    target = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped else ip
    return (
        target.is_private
        or target.is_loopback
        or target.is_link_local
        or target.is_reserved
        or target.is_unspecified
        or target.is_multicast
    )


def _validate_url(url: str, allow_private: bool = False) -> tuple[str, str]:
    """Validate URL scheme and host, returning (cleaned_url, fallback_title)."""
    cleaned = _clean_url(url)
    if not cleaned:
        raise ValueError("URL must not be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        raise ValueError(
            f"Unsupported URL scheme {parsed.scheme!r}; only 'http' and 'https' are allowed."
        )
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not parsed.netloc or not hostname:
        raise ValueError(f"Invalid URL {cleaned!r}: missing host.")
    if not allow_private and (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or _is_disallowed_ip(hostname)
    ):
        raise ValueError(f"Blocked private or non-public URL host {hostname!r}.")
    fallback_title = f"{parsed.netloc}{parsed.path}".rstrip("/")
    return cleaned, fallback_title


def _parse_x_status_url(url: str) -> tuple[str, str, str] | None:
    """Return (handle, status_id, canonical_url) if url is an X/Twitter status link."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if host not in _X_HOSTS:
        return None
    m = _X_STATUS_RE.match(parsed.path or "")
    if not m:
        return None
    status_id = m.group(1)
    parts = [p for p in (parsed.path or "").split("/") if p]
    handle = parts[0] if parts and parts[0].lower() != "i" else "i"
    canonical = (
        f"https://x.com/{handle}/status/{status_id}"
        if handle != "i"
        else f"https://x.com/i/web/status/{status_id}"
    )
    return handle, status_id, canonical


def _is_x_article_url(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    return host in _X_HOSTS and bool(_X_ARTICLE_RE.match(parsed.path or ""))


def _normalize_entity_map(raw_map: Any) -> dict[str, dict[str, Any]]:
    normalized: dict[str, dict[str, Any]] = {}
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(v, dict):
                normalized[str(k)] = v
    elif isinstance(raw_map, list):
        for item in raw_map:
            if not isinstance(item, dict) or "key" not in item:
                continue
            val = item.get("value")
            if isinstance(val, dict):
                normalized[str(item["key"])] = val
    return normalized


def _utf16_to_char_map(text: str) -> dict[int, int]:
    mapping: dict[int, int] = {0: 0}
    u16_idx = 0
    for ch_idx, ch in enumerate(text):
        u16_idx += 2 if ord(ch) > 0xFFFF else 1
        mapping[u16_idx] = ch_idx + 1
    return mapping


def _format_code_block(raw_text: str) -> str:
    body = raw_text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    runs = re.findall(r"`+", body)
    fence_len = max((len(r) for r in runs), default=2) + 1
    fence = "`" * max(3, fence_len)
    return f"{fence}\n{body}\n{fence}"


def _apply_draftjs_formatting(
    text: str,
    block: dict[str, Any],
    entity_map: dict[str, dict[str, Any]],
) -> str:
    """Safely apply Draft.js entityRanges (http/https links) and inlineStyleRanges."""
    raw_styles = block.get("inlineStyleRanges")
    raw_entities = block.get("entityRanges")
    if not isinstance(raw_styles, list) and not isinstance(raw_entities, list):
        return text

    u16_map = _utf16_to_char_map(text)
    candidates: list[tuple[int, int, str, str]] = []

    if isinstance(raw_entities, list):
        for er in raw_entities:
            if not isinstance(er, dict):
                continue
            key = er.get("key")
            entity = entity_map.get(str(key)) if key is not None else None
            if not entity or str(entity.get("type") or "").upper() != "LINK":
                continue
            data = entity.get("data") if isinstance(entity.get("data"), dict) else {}
            url = safe_http_url(data.get("url"))
            if not url:
                continue
            offset = er.get("offset")
            length = er.get("length")
            if not isinstance(offset, int) or not isinstance(length, int) or length <= 0:
                continue
            start = u16_map.get(offset)
            end = u16_map.get(offset + length)
            if start is not None and end is not None and 0 <= start < end <= len(text):
                candidates.append((start, end, "link", url.replace("(", "%28").replace(")", "%29")))

    style_markers = {
        "bold": "**",
        "italic": "*",
        "strikethrough": "~~",
        "code": "`",
    }
    if isinstance(raw_styles, list):
        for sr in raw_styles:
            if not isinstance(sr, dict):
                continue
            style_name = str(sr.get("style") or "").lower()
            marker = style_markers.get(style_name)
            if not marker:
                continue
            offset = sr.get("offset")
            length = sr.get("length")
            if not isinstance(offset, int) or not isinstance(length, int) or length <= 0:
                continue
            start = u16_map.get(offset)
            end = u16_map.get(offset + length)
            if start is not None and end is not None and 0 <= start < end <= len(text):
                candidates.append((start, end, "style", marker))

    if not candidates:
        return text

    # Prefer links and longer ranges first; skip overlapping spans cleanly.
    candidates.sort(key=lambda item: (item[0], 0 if item[2] == "link" else 1, -(item[1] - item[0])))
    selected: list[tuple[int, int, str, str]] = []
    last_end = -1
    for item in candidates:
        if item[0] >= last_end:
            selected.append(item)
            last_end = item[1]

    out = text
    for start, end, kind, payload in reversed(selected):
        segment = out[start:end]
        if not segment.strip():
            continue
        if kind == "link":
            replacement = f"[{segment}]({payload})"
        elif payload == "`":
            replacement = f"`` {segment} ``" if "`" in segment else f"`{segment}`"
        else:
            lead = segment[: len(segment) - len(segment.lstrip())]
            trail = segment[len(segment.rstrip()) :]
            core = segment.strip()
            replacement = f"{lead}{payload}{core}{payload}{trail}"
        out = out[:start] + replacement + out[end:]
    return out


def _format_photo_block(photo: dict[str, Any]) -> str | None:
    url = safe_http_url(photo.get("url"))
    if not url:
        return None
    raw_alt = str(photo.get("altText") or photo.get("alt") or "").strip()
    alt = re.sub(r"\s+", " ", raw_alt).replace("[", "").replace("]", "") or "image"
    safe_target = url.replace("(", "%28").replace(")", "%29")
    return f"![{alt}]({safe_target})"


def _extract_x_article_markdown(tweet: dict[str, Any]) -> tuple[str, str] | None:
    """Extract (title, body_md) from an FxTwitter tweet.article object if present."""
    article = tweet.get("article")
    if not isinstance(article, dict):
        return None
    art_title = strip_invisible_and_normalize_newlines(str(article.get("title") or "")).strip()
    body_parts: list[str] = []
    content = article.get("content")
    entity_map = _normalize_entity_map(
        content.get("entityMap") if isinstance(content, dict) else None
    )
    if isinstance(content, dict) and isinstance(content.get("blocks"), list):
        for block in content["blocks"]:
            if not isinstance(block, dict):
                continue
            btype = str(block.get("type") or "").lower()
            raw_text = str(block.get("text") or "")
            if btype == "code-block":
                cleaned_code = raw_text.replace("\r\n", "\n").replace("\r", "\n")
                if cleaned_code.strip():
                    body_parts.append(_format_code_block(cleaned_code))
                continue
            if not raw_text.strip() or btype == "atomic":
                continue
            formatted = strip_invisible_and_normalize_newlines(
                _apply_draftjs_formatting(raw_text, block, entity_map)
            ).strip()
            if not formatted:
                continue
            if btype in {"header-one", "header"}:
                body_parts.append(f"## {formatted}")
            elif btype in {"header-two", "sub-header"}:
                body_parts.append(f"### {formatted}")
            elif btype == "header-three":
                body_parts.append(f"#### {formatted}")
            elif btype == "header-four":
                body_parts.append(f"##### {formatted}")
            elif btype == "blockquote":
                quoted = "\n".join(
                    f"> {line}" if line.strip() else ">" for line in formatted.splitlines()
                )
                body_parts.append(quoted)
            elif btype == "unordered-list-item":
                body_parts.append(f"- {formatted}")
            elif btype == "ordered-list-item":
                body_parts.append(f"1. {formatted}")
            else:
                body_parts.append(formatted)
    if not body_parts:
        preview = strip_invisible_and_normalize_newlines(
            str(article.get("preview_text") or "")
        ).strip()
        if preview:
            body_parts.append(preview)
    if not body_parts:
        return None
    return art_title, "\n\n".join(body_parts)


def _format_fxtwitter_tweet(tweet: dict[str, Any]) -> tuple[str, str, str, dict[str, Any]] | None:
    """Format an FxTwitter tweet dict into (title, body_md, author_label, extra_meta)."""
    author = tweet.get("author") if isinstance(tweet.get("author"), dict) else {}
    author_name = strip_invisible_and_normalize_newlines(str(author.get("name") or "")).strip()
    screen_name = strip_invisible_and_normalize_newlines(
        str(author.get("screen_name") or "")
    ).strip()
    author_label = (
        f"{author_name} (@{screen_name})"
        if author_name and screen_name
        else (f"@{screen_name}" if screen_name else author_name or "X Author")
    )
    created_at = strip_invisible_and_normalize_newlines(
        str(tweet.get("created_at") or "")
    ).strip()

    article_data = _extract_x_article_markdown(tweet)
    if article_data is not None:
        art_title, art_body = article_data
        title = art_title or f"{author_label} · X Article"
        extra: dict[str, Any] = {"author": author_label, "content_kind": "x_article"}
        if created_at:
            extra["published_time"] = created_at
        return title, art_body, author_label, extra

    text = strip_invisible_and_normalize_newlines(str(tweet.get("text") or "")).strip()
    if not text and isinstance(tweet.get("raw_text"), dict):
        text = strip_invisible_and_normalize_newlines(
            str(tweet["raw_text"].get("text") or "")
        ).strip()
    parts: list[str] = []
    if text:
        parts.append(text)

    quote_obj = tweet.get("quote")
    if isinstance(quote_obj, dict):
        q_author = quote_obj.get("author") if isinstance(quote_obj.get("author"), dict) else {}
        q_handle = strip_invisible_and_normalize_newlines(
            str(q_author.get("screen_name") or "")
        ).strip()
        q_text = strip_invisible_and_normalize_newlines(str(quote_obj.get("text") or "")).strip()
        if q_text:
            prefix = f"@{q_handle}: " if q_handle else ""
            quoted_lines = "\n".join(
                f"> {line}" if line.strip() else ">"
                for line in f"{prefix}{q_text}".splitlines()
            )
            parts.append(quoted_lines)

    media = tweet.get("media") if isinstance(tweet.get("media"), dict) else {}
    for photo in (media.get("photos") or []) if isinstance(media.get("photos"), list) else []:
        if isinstance(photo, dict):
            photo_md = _format_photo_block(photo)
            if photo_md:
                parts.append(photo_md)

    body_md = "\n\n".join(parts).strip()
    if not body_md:
        return None
    snippet = re.sub(r"\s+", " ", text or body_md)[:48].strip()
    title = f"{author_label}: {snippet}" if snippet else author_label
    extra = {"author": author_label, "content_kind": "x_post"}
    if created_at:
        extra["published_time"] = created_at
    return title, body_md, author_label, extra


def _parse_jina_envelope(raw_text: str) -> tuple[dict[str, str], str]:
    """Parse Jina Reader text/markdown envelope headers if present."""
    normalized = strip_invisible_and_normalize_newlines(raw_text).strip()
    if not normalized:
        return {}, ""

    lines = normalized.splitlines()
    envelope: dict[str, str] = {}

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith(_MARKDOWN_MARKER):
            inline_content = stripped[len(_MARKDOWN_MARKER) :].strip()
            body_lines = [inline_content] if inline_content else []
            body_lines.extend(lines[idx + 1 :])
            return envelope, "\n".join(body_lines).strip()

        matched_field = False
        for prefix, key in _ENVELOPE_FIELDS.items():
            if stripped.startswith(prefix):
                value = stripped[len(prefix) :].strip()
                if value:
                    envelope[key] = value
                matched_field = True
                break

        if not matched_field:
            break

    return {}, normalized


def _derive_title(markdown: str, fallback: str) -> str:
    """Derive a title from the first Markdown H1 heading outside code fences."""
    in_code_block = False
    for line in markdown.splitlines():
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue
        match = _H1_RE.match(line)
        if match:
            return match.group(1).strip()
    return fallback


class JinaReaderClient:
    """Fetch web pages as clean Markdown via Jina Reader (with no-login X/Twitter support)."""

    def __init__(
        self,
        base_url: str = "https://r.jina.ai",
        api_key: str | None = None,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        allow_private: bool = False,
        max_bytes: int = _DEFAULT_MAX_BYTES,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.timeout = timeout
        self.transport = transport
        self.allow_private = allow_private
        self.max_bytes = max_bytes

    def _get_json(self, client: httpx.Client, url: str) -> dict[str, Any] | None:
        try:
            resp = client.get(url, headers={"Accept": "application/json"})
            if resp.status_code != 200:
                return None
            data = resp.json()
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _fetch_x_status(
        self, handle: str, status_id: str, canonical_url: str
    ) -> tuple[str, str, dict[str, Any]] | None:
        """Attempt no-login X post/thread/article retrieval via FxTwitter, vxTwitter, oEmbed."""
        bounded_timeout = min(float(self.timeout), _X_MIRROR_MAX_TIMEOUT)
        with httpx.Client(
            timeout=httpx.Timeout(bounded_timeout, connect=min(bounded_timeout, 8.0)),
            transport=self.transport,
            follow_redirects=True,
            headers={"User-Agent": "doc-tor/0.5.2 (+https://github.com/DonnyZhang/doc-tor)"},
        ) as client:
            # 1. FxTwitter /2/thread/{id} (fast, includes full thread & optional article)
            thread_data = self._get_json(
                client, f"https://api.fxtwitter.com/2/thread/{status_id}"
            )
            if thread_data:
                raw_thread = thread_data.get("thread")
                if isinstance(raw_thread, list) and raw_thread:
                    formatted_items = [
                        item
                        for t in raw_thread
                        if isinstance(t, dict) and (item := _format_fxtwitter_tweet(t)) is not None
                    ]
                    if formatted_items:
                        first_title, _, author_label, extra = formatted_items[0]
                        bodies = [b for _, b, _, _ in formatted_items]
                        if len(bodies) > 1:
                            extra["content_kind"] = "x_thread"
                            extra["tweet_count"] = len(bodies)
                        merged_meta: dict[str, Any] = {
                            "source_url": canonical_url,
                            "fetcher": "fxtwitter-thread",
                            "tags": ["x-post"],
                            **extra,
                        }
                        body_md = "\n\n---\n\n".join(bodies)
                        md = normalize_to_markdown(
                            body_md,
                            title=first_title,
                            fmt="markdown",
                            metadata=merged_meta,
                            ensure_heading=True,
                        )
                        return first_title, md, merged_meta
                single = thread_data.get("tweet")
                if isinstance(single, dict):
                    fmt_single = _format_fxtwitter_tweet(single)
                    if fmt_single is not None:
                        title, body_md, _, extra = fmt_single
                        merged_meta = {
                            "source_url": canonical_url,
                            "fetcher": "fxtwitter-status",
                            "tags": ["x-post"],
                            **extra,
                        }
                        md = normalize_to_markdown(
                            body_md,
                            title=title,
                            fmt="markdown",
                            metadata=merged_meta,
                            ensure_heading=True,
                        )
                        return title, md, merged_meta

            # 2. FxTwitter legacy /{handle}/status/{id}
            fx_data = self._get_json(
                client, f"https://api.fxtwitter.com/{handle}/status/{status_id}"
            )
            if fx_data and isinstance(fx_data.get("tweet"), dict):
                fmt_fx = _format_fxtwitter_tweet(fx_data["tweet"])
                if fmt_fx is not None:
                    title, body_md, _, extra = fmt_fx
                    merged_meta = {
                        "source_url": canonical_url,
                        "fetcher": "fxtwitter-status",
                        "tags": ["x-post"],
                        **extra,
                    }
                    md = normalize_to_markdown(
                        body_md,
                        title=title,
                        fmt="markdown",
                        metadata=merged_meta,
                        ensure_heading=True,
                    )
                    return title, md, merged_meta

            # 3. vxTwitter fallback
            vx_data = self._get_json(
                client, f"https://api.vxtwitter.com/{handle}/status/{status_id}"
            )
            if vx_data and str(vx_data.get("text") or "").strip():
                text = strip_invisible_and_normalize_newlines(str(vx_data["text"])).strip()
                user_name = strip_invisible_and_normalize_newlines(
                    str(vx_data.get("user_name") or "")
                ).strip()
                screen_name = strip_invisible_and_normalize_newlines(
                    str(vx_data.get("user_screen_name") or "")
                ).strip()
                author_label = (
                    f"{user_name} (@{screen_name})"
                    if user_name and screen_name
                    else (f"@{screen_name}" if screen_name else user_name or "X Author")
                )
                vx_parts = [text]
                media_ext = vx_data.get("media_extended")
                if isinstance(media_ext, list):
                    for item in media_ext:
                        if (
                            isinstance(item, dict)
                            and str(item.get("type") or "").lower() == "image"
                        ):
                            photo_md = _format_photo_block(item)
                            if photo_md:
                                vx_parts.append(photo_md)
                snippet = re.sub(r"\s+", " ", text)[:48].strip()
                title = f"{author_label}: {snippet}" if snippet else author_label
                created_at = strip_invisible_and_normalize_newlines(
                    str(vx_data.get("date") or "")
                ).strip()
                extra = {"author": author_label, "content_kind": "x_post"}
                if created_at:
                    extra["published_time"] = created_at
                merged_meta = {
                    "source_url": canonical_url,
                    "fetcher": "vxtwitter",
                    "tags": ["x-post"],
                    **extra,
                }
                md = normalize_to_markdown(
                    "\n\n".join(vx_parts),
                    title=title,
                    fmt="markdown",
                    metadata=merged_meta,
                    ensure_heading=True,
                )
                return title, md, merged_meta

            # 4. Official Twitter oEmbed fallback
            encoded_url = quote(canonical_url, safe="")
            oembed = self._get_json(
                client,
                f"https://publish.twitter.com/oembed?omit_script=true&url={encoded_url}",
            )
            if oembed and str(oembed.get("html") or "").strip():
                raw_html = str(oembed["html"])
                plain = html.unescape(_HTML_TAG_RE.sub(" ", raw_html))
                plain = re.sub(r"\s+", " ", strip_invisible_and_normalize_newlines(plain)).strip()
                if plain:
                    author_name = (
                        strip_invisible_and_normalize_newlines(
                            str(oembed.get("author_name") or "X Author")
                        ).strip()
                        or "X Author"
                    )
                    snippet = plain[:48].strip()
                    title = f"{author_name}: {snippet}" if snippet else author_name
                    merged_meta = {
                        "source_url": canonical_url,
                        "fetcher": "x-oembed",
                        "author": author_name,
                        "content_kind": "x_post",
                        "tags": ["x-post"],
                    }
                    md = normalize_to_markdown(
                        plain,
                        title=title,
                        fmt="markdown",
                        metadata=merged_meta,
                        ensure_heading=True,
                    )
                    return title, md, merged_meta

        return None

    def fetch(self, url: str) -> tuple[str, str, dict[str, Any]]:
        """Fetch a URL and return (title, markdown, metadata)."""
        cleaned_url, fallback_title = _validate_url(url, allow_private=self.allow_private)

        x_info = _parse_x_status_url(cleaned_url)
        if x_info is not None:
            x_result = self._fetch_x_status(*x_info)
            if x_result is not None:
                return x_result

        target_url = f"{self.base_url.rstrip('/')}/{cleaned_url}"

        headers = {"Accept": "text/markdown"}
        if self.api_key and self.api_key.strip():
            headers["Authorization"] = f"Bearer {self.api_key.strip()}"

        try:
            with (
                httpx.Client(
                    timeout=self.timeout,
                    transport=self.transport,
                    follow_redirects=True,
                ) as client,
                client.stream("GET", target_url, headers=headers) as response,
            ):
                response.raise_for_status()
                content_length = response.headers.get("content-length")
                if content_length is not None:
                    try:
                        declared_size = int(content_length)
                    except ValueError:
                        declared_size = None
                    if declared_size is not None and declared_size > self.max_bytes:
                        raise UrlFetchError(
                            f"Response from Jina Reader for {cleaned_url} exceeds max_bytes "
                            f"({declared_size} > {self.max_bytes})."
                        )
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > self.max_bytes:
                        raise UrlFetchError(
                            f"Response from Jina Reader for {cleaned_url} exceeds max_bytes "
                            f"({self.max_bytes})."
                        )
                encoding = response.encoding or "utf-8"
                response_text = raw.decode(encoding, errors="replace")
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if x_info is not None or _is_x_article_url(cleaned_url):
                raise UrlFetchError(
                    "无法免登录读取该 X 链接（可能是受限推文或 X Articles 长文）。"
                    "请在 X App 中全选复制正文后，直接分享或粘贴文本收录到 doc-tor。"
                ) from exc
            if status == 429:
                raise UrlFetchError(
                    f"Jina Reader rate limit exceeded (HTTP 429) for {cleaned_url}. "
                    "Set DOC_TOR_JINA_API_KEY to increase rate limits."
                ) from exc
            raise UrlFetchError(
                f"Jina Reader returned HTTP {status} for {cleaned_url}."
            ) from exc
        except httpx.RequestError as exc:
            if x_info is not None or _is_x_article_url(cleaned_url):
                raise UrlFetchError(
                    f"无法免登录读取该 X 链接（{exc}）。"
                    "请在 X App 中复制正文后直接粘贴或分享文本收录到 doc-tor。"
                ) from exc
            raise UrlFetchError(
                f"Failed to fetch {cleaned_url} via Jina Reader: {exc}"
            ) from exc

        envelope, raw_markdown = _parse_jina_envelope(response_text)
        markdown = normalize_to_markdown(raw_markdown, fmt="markdown", ensure_heading=False)
        title = envelope.get("title") or _derive_title(markdown, fallback_title)

        metadata: dict[str, Any] = {
            "source_url": cleaned_url,
            "fetcher": "jina-reader",
        }
        if "jina_url_source" in envelope:
            metadata["jina_url_source"] = envelope["jina_url_source"]
        if "published_time" in envelope:
            metadata["published_time"] = envelope["published_time"]
        return title, markdown, metadata
