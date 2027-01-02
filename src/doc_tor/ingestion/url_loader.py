"""URL ingestion loader backed by Jina Reader, no-login X/Twitter, and WeChat MP support."""

from __future__ import annotations

import codecs
import html
import ipaddress
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlparse

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from doc_tor.ingestion.markdown_normalizer import (
    normalize_to_markdown,
    safe_http_url,
    strip_invisible_and_normalize_newlines,
)

logger = logging.getLogger("uvicorn.error")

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
        "m.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
        "m.twitter.com",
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
    r"^/(?:i/web|[A-Za-z0-9_]{1,32})/status(?:es)?/(\d+)(?:/|$)", re.IGNORECASE
)
_X_ARTICLE_RE = re.compile(
    r"^/(i|[A-Za-z0-9_]{1,32})/articles?/(\d+)(?:/|$)", re.IGNORECASE
)
ImageUrlMapper = Callable[[str], str]
GDRIVE_FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
GDRIVE_IMAGE_URI_RE = re.compile(r"^gdrive://file/([A-Za-z0-9_-]{8,128})$")
_X_BLOCKED_URL_MARKERS = ("/i/flow/login", "/login", "/account/access")
_X_BLOCKED_TEXT_MARKERS = (
    "log in to x",
    "sign in to x",
    "don't miss what's happening",
    "don’t miss what’s happening",
    "people on x are the first to know",
    "javascript is not available",
    "we’ve detected that javascript is disabled",
    "we've detected that javascript is disabled",
    "something went wrong. try reloading",
    "this page doesn’t exist",
    "this page doesn't exist",
    "登录 x",
    "立即登录",
    "不要错过正在发生的事",
)
_X_GENERIC_TITLES = frozenset(
    {
        "x",
        "twitter",
        "x. it’s what’s happening / x",
        "x. it's what's happening / x",
        "log in to x / x",
        "sign in to x",
    }
)
_X_HTML_NOISE_SELECTORS = (
    "nav",
    "footer",
    "button",
    "script",
    "style",
    "noscript",
    "svg",
    "template",
    "[role='group']",
    "[data-testid='caret']",
    "[data-testid='reply']",
    "[data-testid='retweet']",
    "[data-testid='like']",
    "[data-testid='bookmark']",
    "[data-testid='share']",
    "[data-testid='app-bar-back']",
)
_X_NOISE_IMG_MARKERS = (
    "pbs.twimg.com/profile_images/",
    "pbs.twimg.com/profile_banners/",
    "abs-0.twimg.com/emoji/",
    "abs.twimg.com/emoji/",
)
_WECHAT_HOSTS = frozenset({"mp.weixin.qq.com"})
_WECHAT_SHORT_PATH_RE = re.compile(r"^/s/([A-Za-z0-9_-]+)(?:/|$)")
_WECHAT_FETCH_MAX_TIMEOUT = 20.0
_WECHAT_HTML_MAX_BYTES = 16 * 1024 * 1024
_WECHAT_TRACKING_QUERY_KEYS = frozenset(
    {
        "mpshare",
        "scene",
        "srcid",
        "sharer_shareinfo",
        "sharer_shareinfo_first",
        "poc_token",
        "exportkey",
        "pass_ticket",
        "wx_header",
        "subscene",
        "clicktime",
        "enterid",
        "ascene",
        "devicetype",
        "version",
        "lang",
        "nettype",
        "fontscale",
        "abtest_cookie",
        "from",
        "isappinstalled",
    }
)
_WECHAT_CORE_QUERY_KEYS = ("__biz", "mid", "idx", "sn")
_WECHAT_VERIFY_URL_MARKERS = ("wappoc_appmsgcaptcha", "secitptpage", "appmsgcaptcha")
_WECHAT_VERIFY_TEXT_MARKERS = ("环境异常", "当前环境异常", "完成验证后即可继续访问", "去验证")
_WECHAT_DELETED_TEXT_MARKERS = (
    "该内容已被发布者删除",
    "此内容因违规无法查看",
    "此内容已被投诉",
    "该公众号已被封禁",
    "该内容暂时无法查看",
)
_WECHAT_GENERIC_TITLES = frozenset(
    {"微信公众平台", "weixin official accounts platform", "微信", "wechat"}
)
_WECHAT_SKIP_TAGS = frozenset(
    {"script", "style", "noscript", "svg", "template", "mpvoice", "qqmusic", "iframe"}
)
_WECHAT_BLOCK_TAGS = frozenset(
    {
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "p",
        "ul",
        "ol",
        "pre",
        "table",
        "blockquote",
        "hr",
        "section",
        "div",
        "figure",
        "article",
        "main",
        "figcaption",
        "center",
        "header",
        "footer",
    }
)
_WECHAT_BOLD_WEIGHT_RE = re.compile(r"font-weight\s*:\s*(bold|bolder|[6-9]00)\b", re.IGNORECASE)
_WECHAT_DISPLAY_NONE_RE = re.compile(r"display\s*:\s*none\b", re.IGNORECASE)
_WECHAT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
_LEADING_URL_PUNCT = "\"'“‘([<{（【《〈「『"
_TRAILING_URL_PUNCT = ".,;:!?)]}>）】》。，、！？；：\"'”’》〉」』"
_X_MIRROR_MAX_TIMEOUT = 15.0


class UrlFetchError(RuntimeError):
    """Raised when fetching a URL via Jina Reader fails."""


def _clean_url(url: str) -> str:
    """Remove invisible zero-width chars, wrapper quotes/brackets, and trailing punctuation."""
    cleaned = _ZERO_WIDTH_RE.sub("", url or "").strip()
    while cleaned and cleaned[0] in _LEADING_URL_PUNCT:
        cleaned = cleaned[1:].strip()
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
    return cleaned.replace("&amp;", "&")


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


def _resolve_mapped_image_url(
    raw_url: str,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str:
    """校验原始图片地址，并仅在映射结果符合 gdrive://file/<id> 或 http(s) 时采用替换值。"""
    url = safe_http_url(raw_url)
    if not url:
        return ""
    if image_url_mapper is None:
        return url
    mapped = (image_url_mapper(url) or "").strip()
    if not mapped:
        return url
    if GDRIVE_IMAGE_URI_RE.match(mapped):
        return mapped
    safe_mapped = safe_http_url(mapped)
    return safe_mapped or url


def _is_x_host(host: str) -> bool:
    normalized = (host or "").strip().lower().rstrip(".")
    return bool(
        normalized in _X_HOSTS
        or normalized.endswith(".x.com")
        or normalized.endswith(".twitter.com")
    )


def is_x_domain_url(url: str) -> bool:
    """判断 URL 是否属于 X / Twitter 及其常见镜像域名。"""
    try:
        parsed = urlparse(_clean_url(url))
    except ValueError:
        return False
    return parsed.scheme.lower() in _ALLOWED_SCHEMES and _is_x_host(parsed.hostname or "")


def _parse_x_status_url(url: str) -> tuple[str, str, str] | None:
    """Return (handle, status_id, canonical_url) if url is an X/Twitter status link."""
    parsed = urlparse(_clean_url(url))
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not _is_x_host(host):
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
    parsed = urlparse(_clean_url(url))
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    return _is_x_host(host) and bool(_X_ARTICLE_RE.match(parsed.path or ""))


def canonicalize_x_url(url: str) -> str:
    """将 X / Twitter 状态或文章链接归一化为不含追踪参数的标准 x.com 地址。"""
    cleaned = _clean_url(url)
    status_info = _parse_x_status_url(cleaned)
    if status_info is not None:
        return status_info[2]
    parsed = urlparse(cleaned)
    if _is_x_host(parsed.hostname or ""):
        m = _X_ARTICLE_RE.match(parsed.path or "")
        if m:
            scope = m.group(1)
            article_id = m.group(2)
            return (
                f"https://x.com/i/article/{article_id}"
                if scope.lower() == "i"
                else f"https://x.com/{scope}/article/{article_id}"
            )
    return cleaned


def _parse_wechat_article_url(url: str) -> tuple[str, str] | None:
    """Return (fetch_url, canonical_url) for mp.weixin.qq.com article links."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if host not in _WECHAT_HOSTS:
        return None
    path = parsed.path or ""
    short_match = _WECHAT_SHORT_PATH_RE.match(path)
    if short_match:
        short_url = f"https://mp.weixin.qq.com/s/{short_match.group(1)}"
        return short_url, short_url
    if path in {"/s", "/s/"} or path.startswith("/mp/appmsg/show"):
        raw_pairs = parse_qsl(parsed.query, keep_blank_values=False)
        fetch_pairs = [
            (k, v) for k, v in raw_pairs if k.lower() not in _WECHAT_TRACKING_QUERY_KEYS
        ]
        norm_path = "/s" if path == "/s/" else path
        fetch_url = f"https://mp.weixin.qq.com{norm_path}"
        if fetch_pairs:
            fetch_url = f"{fetch_url}?{urlencode(fetch_pairs)}"
        core_map = {k: v for k, v in fetch_pairs if k in _WECHAT_CORE_QUERY_KEYS}
        if "__biz" in core_map and "mid" in core_map:
            core_pairs = [(k, core_map[k]) for k in _WECHAT_CORE_QUERY_KEYS if k in core_map]
            canonical_url = f"https://mp.weixin.qq.com/s?{urlencode(core_pairs)}"
        else:
            canonical_url = fetch_url
        return fetch_url, canonical_url
    return None


def _decode_wechat_js_str(raw: str) -> str:
    """Decode common JS-escaped HTML sequences found in WeChat article script blocks."""
    decoded = (
        (raw or "")
        .replace(r"\x26", "&")
        .replace(r"\x3c", "<")
        .replace(r"\x3e", ">")
        .replace(r"\x22", '"')
        .replace(r"\x27", "'")
        .replace(r"\/", "/")
        .replace(r'\"', '"')
        .replace(r"\'", "'")
    )
    decoded = html.unescape(decoded)
    return strip_invisible_and_normalize_newlines(decoded).strip()


def _normalize_wechat_img_url(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = _ZERO_WIDTH_RE.sub("", raw).strip()
    if not cleaned or cleaned.lower().startswith("data:"):
        return ""
    if cleaned.startswith("//"):
        cleaned = f"https:{cleaned}"
    return safe_http_url(cleaned)


def _extract_wechat_img_src(
    tag: Tag,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str:
    for attr in ("data-src", "data-original", "data-actualsrc", "src"):
        resolved = _normalize_wechat_img_url(tag.get(attr))
        if resolved:
            return _resolve_mapped_image_url(resolved, image_url_mapper)
    return ""


def _clean_wechat_inline_ws(raw: str) -> str:
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in raw.split("\n")]
    return "\n".join(line for line in lines if line != "").strip()


def _escape_wechat_md_url(url: str) -> str:
    return url.replace("(", "%28").replace(")", "%29")


def _clean_wechat_md_alt(raw: Any) -> str:
    text = re.sub(r"\s+", " ", str(raw or "")).strip()
    return text.replace("[", "").replace("]", "") or "image"


def _is_wechat_display_none(tag: Tag) -> bool:
    style = str(tag.get("style") or "")
    return bool(style and _WECHAT_DISPLAY_NONE_RE.search(style))


def _is_wechat_bold_span(tag: Tag) -> bool:
    style = str(tag.get("style") or "")
    return bool(style and _WECHAT_BOLD_WEIGHT_RE.search(style))


def _is_wechat_code_snippet(tag: Tag) -> bool:
    classes = tag.get("class")
    if isinstance(classes, list):
        return any(c in {"code-snippet__fix", "code-snippet"} for c in classes)
    return False


def _render_wechat_inline_node(
    node: Any,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str:
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        text = strip_invisible_and_normalize_newlines(str(node)).replace("\xa0", " ")
        return re.sub(r"[ \t\n]+", " ", text)
    if not isinstance(node, Tag):
        return ""
    name = node.name.lower()
    if name in _WECHAT_SKIP_TAGS or _is_wechat_display_none(node):
        return ""
    if name == "br":
        return "\n"
    if name == "a":
        label = _clean_wechat_inline_ws(
            "".join(
                _render_wechat_inline_node(c, image_url_mapper=image_url_mapper)
                for c in node.children
            )
        )
        href = safe_http_url(node.get("href"))
        if href:
            return f"[{label or href}]({_escape_wechat_md_url(href)})"
        return label
    if name == "img":
        src = _extract_wechat_img_src(node, image_url_mapper=image_url_mapper)
        if not src:
            return ""
        alt = _clean_wechat_md_alt(node.get("alt"))
        return f"![{alt}]({_escape_wechat_md_url(src)})"
    if name == "code":
        code_text = re.sub(r"\s+", " ", node.get_text("")).strip()
        if not code_text:
            return ""
        return f"`` {code_text} ``" if "`" in code_text else f"`{code_text}`"
    if name in {"strong", "b"} or (name == "span" and _is_wechat_bold_span(node)):
        inner = _clean_wechat_inline_ws(
            "".join(
                _render_wechat_inline_node(c, image_url_mapper=image_url_mapper)
                for c in node.children
            )
        )
        if not inner:
            return ""
        if inner.startswith("**") and inner.endswith("**"):
            return inner
        if inner.startswith("![") and inner.endswith(")"):
            return inner
        return f"**{inner}**"
    if name in {"em", "i"}:
        inner = _clean_wechat_inline_ws(
            "".join(
                _render_wechat_inline_node(c, image_url_mapper=image_url_mapper)
                for c in node.children
            )
        )
        return f"*{inner}*" if inner else ""
    if name in {"del", "s"}:
        inner = _clean_wechat_inline_ws(
            "".join(
                _render_wechat_inline_node(c, image_url_mapper=image_url_mapper)
                for c in node.children
            )
        )
        return f"~~{inner}~~" if inner else ""
    return "".join(
        _render_wechat_inline_node(c, image_url_mapper=image_url_mapper)
        for c in node.children
    )


def _render_wechat_inline_html(
    tag: Tag,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str:
    return _clean_wechat_inline_ws(
        "".join(
            _render_wechat_inline_node(c, image_url_mapper=image_url_mapper)
            for c in tag.children
        )
    )


def _render_wechat_table(
    table: Tag,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [
            _render_wechat_inline_html(cell, image_url_mapper=image_url_mapper)
            .replace("\n", " ")
            .replace("|", "\\|")
            for cell in tr.find_all(["th", "td"])
        ]
        if cells:
            rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    normalized = [r + [""] * (width - len(r)) for r in rows]
    header = "| " + " | ".join(normalized[0]) + " |"
    sep = "| " + " | ".join(["---"] * width) + " |"
    body = ["| " + " | ".join(r) + " |" for r in normalized[1:]]
    return "\n".join([header, sep, *body])


def _render_wechat_code_block(elem: Tag) -> str:
    lang = ""
    pre_tag = elem if elem.name.lower() == "pre" else elem.find("pre")
    for candidate in (elem, pre_tag):
        if not isinstance(candidate, Tag):
            continue
        data_lang = str(candidate.get("data-lang") or "").strip()
        if data_lang and not lang:
            lang = re.sub(r"[^A-Za-z0-9_+#.-]", "", data_lang)
        classes = candidate.get("class")
        if isinstance(classes, list) and not lang:
            for cls in classes:
                if cls.startswith("language-"):
                    lang = re.sub(r"[^A-Za-z0-9_+#.-]", "", cls.removeprefix("language-"))
                    break
    target = pre_tag if isinstance(pre_tag, Tag) else elem
    code_tags = target.find_all("code")
    if len(code_tags) > 1:
        code_lines: list[str] = []
        for code_tag in code_tags:
            if code_tag.find_parent(class_="code-snippet__line-index"):
                continue
            code_lines.append(code_tag.get_text("").replace("\xa0", " "))
        raw_code = "\n".join(code_lines)
    elif len(code_tags) == 1:
        if not lang:
            c_classes = code_tags[0].get("class")
            if isinstance(c_classes, list):
                for cls in c_classes:
                    if cls.startswith("language-"):
                        lang = re.sub(r"[^A-Za-z0-9_+#.-]", "", cls.removeprefix("language-"))
                        break
        raw_code = code_tags[0].get_text("\n").replace("\xa0", " ")
    else:
        raw_code = target.get_text("\n").replace("\xa0", " ")
    body = strip_invisible_and_normalize_newlines(raw_code).strip("\n")
    if not body.strip():
        return ""
    runs = re.findall(r"`+", body)
    fence_len = max((len(r) for r in runs), default=2) + 1
    fence = "`" * max(3, fence_len)
    return f"{fence}{lang}\n{body}\n{fence}"


def _has_wechat_block_descendant(tag: Tag) -> bool:
    for desc in tag.descendants:
        if isinstance(desc, Tag):
            dname = desc.name.lower()
            if dname in _WECHAT_BLOCK_TAGS or _is_wechat_code_snippet(desc):
                return True
    return False


def _render_wechat_blocks(
    container: Tag,
    heading_offset: int = 0,
    image_url_mapper: ImageUrlMapper | None = None,
) -> list[str]:
    blocks: list[str] = []
    inline_buf: list[str] = []

    def _flush_inline() -> None:
        if not inline_buf:
            return
        text = _clean_wechat_inline_ws("".join(inline_buf))
        inline_buf.clear()
        if text:
            blocks.append(text)

    for child in container.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            inline_buf.append(_render_wechat_inline_node(child, image_url_mapper=image_url_mapper))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in _WECHAT_SKIP_TAGS or _is_wechat_display_none(child):
            continue
        classes = child.get("class")
        if isinstance(classes, list) and "code-snippet__line-index" in classes:
            continue

        if _is_wechat_code_snippet(child) or name == "pre":
            _flush_inline()
            code_md = _render_wechat_code_block(child)
            if code_md:
                blocks.append(code_md)
            continue
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            _flush_inline()
            text = (
                _render_wechat_inline_html(child, image_url_mapper=image_url_mapper)
                .replace("\n", " ")
                .strip()
            )
            if text:
                level = min(6, int(name[1]) + heading_offset)
                blocks.append(f"{'#' * level} {text}")
            continue
        if name == "hr":
            _flush_inline()
            blocks.append("---")
            continue
        if name == "blockquote":
            _flush_inline()
            inner_blocks = _render_wechat_blocks(
                child,
                heading_offset=heading_offset,
                image_url_mapper=image_url_mapper,
            )
            raw_quote = "\n\n".join(inner_blocks).strip() or _render_wechat_inline_html(
                child, image_url_mapper=image_url_mapper
            )
            if raw_quote:
                quoted = "\n".join(
                    f"> {line}" if line.strip() else ">" for line in raw_quote.splitlines()
                )
                blocks.append(quoted)
            continue
        if name in {"ul", "ol"}:
            _flush_inline()
            items: list[str] = []
            for idx, li in enumerate(child.find_all("li", recursive=False), start=1):
                item_text = (
                    _render_wechat_inline_html(li, image_url_mapper=image_url_mapper)
                    .replace("\n", " ")
                    .strip()
                )
                if not item_text:
                    continue
                prefix = f"{idx}." if name == "ol" else "-"
                items.append(f"{prefix} {item_text}")
            if items:
                blocks.append("\n".join(items))
            continue
        if name == "table":
            _flush_inline()
            table_md = _render_wechat_table(child, image_url_mapper=image_url_mapper)
            if table_md:
                blocks.append(table_md)
            continue
        if name == "p":
            _flush_inline()
            text = _render_wechat_inline_html(child, image_url_mapper=image_url_mapper)
            if text:
                blocks.append(text)
            continue
        if name == "img":
            _flush_inline()
            src = _extract_wechat_img_src(child, image_url_mapper=image_url_mapper)
            if src:
                alt = _clean_wechat_md_alt(child.get("alt"))
                blocks.append(f"![{alt}]({_escape_wechat_md_url(src)})")
            continue
        if name in _WECHAT_BLOCK_TAGS or (name == "span" and _has_wechat_block_descendant(child)):
            _flush_inline()
            if _has_wechat_block_descendant(child):
                blocks.extend(
                    _render_wechat_blocks(
                        child,
                        heading_offset=heading_offset,
                        image_url_mapper=image_url_mapper,
                    )
                )
            else:
                text = _render_wechat_inline_html(child, image_url_mapper=image_url_mapper)
                if text:
                    blocks.append(text)
            continue
        inline_buf.append(_render_wechat_inline_node(child, image_url_mapper=image_url_mapper))

    _flush_inline()
    return blocks


def _is_wechat_blocked_response(text: str) -> bool:
    """Return True if a Jina Reader response for a WeChat URL is a captcha/verification page."""
    raw = text or ""
    lowered = raw.lower()
    if any(marker in lowered for marker in _WECHAT_VERIFY_URL_MARKERS):
        return True
    if any(marker in raw for marker in _WECHAT_VERIFY_TEXT_MARKERS):
        return True
    envelope, body = _parse_jina_envelope(raw)
    title_l = str(envelope.get("title") or "").strip().lower()
    return title_l in _WECHAT_GENERIC_TITLES and len(body.strip()) < 300


def _extract_wechat_article_from_html(
    html_text: str,
    *,
    final_url: str,
    canonical_url: str,
    diag: dict[str, Any] | None = None,
    image_url_mapper: ImageUrlMapper | None = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """Parse a WeChat Official Account HTML page into (title, canonical_md, metadata)."""
    soup = BeautifulSoup(html_text, "html.parser")
    content_el = soup.select_one("#js_content")
    image_desc_el = soup.select_one("#js_image_desc")

    has_js_content = bool(
        content_el is not None
        and (
            content_el.get_text("", strip=True)
            or content_el.find("img") is not None
        )
    )
    has_image_desc = bool(image_desc_el is not None and image_desc_el.get_text("", strip=True))

    if not has_js_content and not has_image_desc:
        body_text = (
            soup.body.get_text(" ", strip=True) if soup.body else soup.get_text(" ", strip=True)
        )
        for marker in _WECHAT_DELETED_TEXT_MARKERS:
            if marker in body_text:
                if diag is not None:
                    diag["reason"] = "deleted"
                raise UrlFetchError(f"该微信公众号文章无法读取：{marker}。")
        lowered_final = (final_url or "").lower()
        if any(marker in lowered_final for marker in _WECHAT_VERIFY_URL_MARKERS):
            reason = "captcha_url"
        elif any(marker in body_text for marker in _WECHAT_VERIFY_TEXT_MARKERS):
            reason = "captcha_text"
        else:
            reason = "missing_content"
        if diag is not None:
            diag["page_title"] = (
                soup.title.string.strip()[:120] if soup.title and soup.title.string else ""
            )
            diag["body_snippet"] = re.sub(r"\s+", " ", body_text)[:160]
            diag["has_js_content"] = has_js_content
            diag["has_image_desc"] = has_image_desc
            diag["reason"] = reason
        return None

    title = ""
    act_el = soup.select_one("#activity-name")
    if act_el is not None:
        title = strip_invisible_and_normalize_newlines(act_el.get_text(" ", strip=True)).strip()
    if not title or title.lower() in _WECHAT_GENERIC_TITLES:
        og_title = soup.select_one('meta[property="og:title"]')
        if og_title is not None and og_title.get("content"):
            cand = strip_invisible_and_normalize_newlines(str(og_title["content"])).strip()
            if cand and cand.lower() not in _WECHAT_GENERIC_TITLES:
                title = cand
    if not title or title.lower() in _WECHAT_GENERIC_TITLES:
        m_title = re.search(r"var\s+msg_title\s*=\s*['\"]([^'\"]+)['\"]", html_text)
        if m_title:
            cand = _decode_wechat_js_str(m_title.group(1))
            if cand and cand.lower() not in _WECHAT_GENERIC_TITLES:
                title = cand
    if (not title or title.lower() in _WECHAT_GENERIC_TITLES) and soup.title and soup.title.string:
        cand = strip_invisible_and_normalize_newlines(soup.title.string).strip()
        if cand and cand.lower() not in _WECHAT_GENERIC_TITLES:
            title = cand

    account = ""
    js_name_el = soup.select_one("#js_name")
    if js_name_el is not None:
        account = strip_invisible_and_normalize_newlines(
            js_name_el.get_text(" ", strip=True)
        ).strip()
    if not account:
        m_nick = re.search(r"var\s+nickname\s*=\s*htmlDecode\(['\"]([^'\"]+)['\"]\)", html_text)
        if m_nick:
            account = _decode_wechat_js_str(m_nick.group(1))
    if not account:
        meta_author = soup.select_one('meta[name="author"]')
        if meta_author is not None and meta_author.get("content"):
            account = strip_invisible_and_normalize_newlines(str(meta_author["content"])).strip()

    indiv_author = ""
    m_author = re.search(r"var\s+author\s*=\s*['\"]([^'\"]+)['\"]", html_text)
    if m_author:
        indiv_author = _decode_wechat_js_str(m_author.group(1))
    if not indiv_author:
        for meta_span in soup.select("#meta_content .rich_media_meta_text"):
            span_id = str(meta_span.get("id") or "")
            if span_id in {"publish_time", "js_ip_wording", "js_a11y_comma"}:
                continue
            cand = strip_invisible_and_normalize_newlines(
                meta_span.get_text(" ", strip=True)
            ).strip()
            if not cand or cand == "原创" or cand == account:
                continue
            if re.match(r"^\d{4}[-年/]\d{1,2}[-月/]\d{1,2}", cand):
                continue
            indiv_author = cand
            break

    if indiv_author and account and indiv_author != account:
        author_label = f"{indiv_author}（{account}）"
    else:
        author_label = account or indiv_author

    published_time = ""
    pub_el = soup.select_one("#publish_time")
    if pub_el is not None:
        published_time = strip_invisible_and_normalize_newlines(
            pub_el.get_text(" ", strip=True)
        ).strip()
    if not published_time:
        m_ct = re.search(r"var\s+ct\s*=\s*['\"]?(\d{9,12})['\"]?", html_text)
        if not m_ct:
            m_ct = re.search(r"create_time\s*:\s*JsDecode\(['\"](\d{9,12})['\"]\)", html_text)
        if m_ct:
            ts = int(m_ct.group(1))
            published_time = datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    description = ""
    meta_desc = soup.select_one('meta[name="description"]')
    if meta_desc is not None and meta_desc.get("content"):
        description = strip_invisible_and_normalize_newlines(str(meta_desc["content"])).strip()

    resolved_canonical_url = canonical_url
    for cand_url in (
        str((soup.select_one('meta[property="og:url"]') or {}).get("content") or ""),
        (
            _decode_wechat_js_str(m_link.group(1))
            if (m_link := re.search(r"var\s+msg_link\s*=\s*['\"]([^'\"]+)['\"]", html_text))
            else ""
        ),
    ):
        cand_clean = _clean_url(cand_url)
        if not cand_clean:
            continue
        parsed_cand = urlparse(cand_clean)
        short_match = _WECHAT_SHORT_PATH_RE.match(parsed_cand.path or "")
        if (parsed_cand.hostname or "").lower() in _WECHAT_HOSTS and short_match:
            resolved_canonical_url = f"https://mp.weixin.qq.com/s/{short_match.group(1)}"
            break

    blocks: list[str] = []
    if content_el is not None:
        heading_offset = 1 if content_el.find("h1") is not None else 0
        blocks = _render_wechat_blocks(
            content_el,
            heading_offset=heading_offset,
            image_url_mapper=image_url_mapper,
        )

    if not blocks:
        if image_desc_el is not None:
            desc_blocks = _render_wechat_blocks(
                image_desc_el,
                heading_offset=0,
                image_url_mapper=image_url_mapper,
            )
            blocks.extend(desc_blocks)
        if not blocks and description:
            blocks.append(description)
        og_image = soup.select_one('meta[property="og:image"]')
        if og_image is not None and og_image.get("content"):
            img_url = _normalize_wechat_img_url(str(og_image["content"]))
            if img_url:
                resolved_cover = _resolve_mapped_image_url(img_url, image_url_mapper)
                blocks.append(f"![cover]({_escape_wechat_md_url(resolved_cover)})")

    body_md = "\n\n".join(blocks).strip()
    if not body_md:
        if diag is not None:
            diag["reason"] = "empty_body_md"
        return None

    resolved_title = title or author_label or "微信公众号文章"
    merged_meta: dict[str, Any] = {
        "source_url": resolved_canonical_url,
        "fetcher": "wechat-html",
        "content_kind": "wechat_article",
        "tags": ["wechat-article"],
    }
    if author_label:
        merged_meta["author"] = author_label
    if account:
        merged_meta["wechat_account"] = account
    if published_time:
        merged_meta["published_time"] = published_time
    if description:
        merged_meta["description"] = description

    md = normalize_to_markdown(
        body_md,
        title=resolved_title,
        fmt="markdown",
        metadata=merged_meta,
        ensure_heading=True,
    )
    return resolved_title, md, merged_meta


# 公开导出别名，供客户端打包入库路由复用纯解析内核。
clean_url = _clean_url
parse_wechat_article_url = _parse_wechat_article_url
parse_x_status_url = _parse_x_status_url
is_x_article_url = _is_x_article_url
extract_wechat_article_from_html = _extract_wechat_article_from_html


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


def _extract_media_url(obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    media_info = obj.get("media_info") if isinstance(obj.get("media_info"), dict) else {}
    for candidate in (
        media_info.get("original_img_url"),
        media_info.get("url"),
        obj.get("original_img_url"),
        obj.get("url"),
        obj.get("media_url_https"),
        obj.get("media_url"),
        obj.get("src"),
    ):
        url = safe_http_url(candidate)
        if url:
            return url
    return ""


def _format_photo_block(
    photo: dict[str, Any],
    *,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str | None:
    url = _extract_media_url(photo)
    if not url:
        return None
    resolved = _resolve_mapped_image_url(url, image_url_mapper)
    raw_alt = str(photo.get("altText") or photo.get("alt") or "").strip()
    alt = re.sub(r"\s+", " ", raw_alt).replace("[", "").replace("]", "") or "image"
    safe_target = _escape_wechat_md_url(resolved)
    return f"![{alt}]({safe_target})"


def _build_x_media_entities_map(article: dict[str, Any]) -> dict[str, tuple[str, str]]:
    """索引 X Article 的 media_entities 列表或字典为 media_id -> (url, alt)。"""
    media_map: dict[str, tuple[str, str]] = {}
    raw_entities = article.get("media_entities")
    if isinstance(raw_entities, list):
        for entry in raw_entities:
            if not isinstance(entry, dict):
                continue
            mid = str(entry.get("media_id") or entry.get("id") or "").strip()
            url = _extract_media_url(entry)
            alt = str(
                entry.get("altText")
                or entry.get("alt")
                or (
                    entry.get("media_info", {}).get("alt_text")
                    if isinstance(entry.get("media_info"), dict)
                    else ""
                )
                or ""
            ).strip()
            if mid and url:
                media_map[mid] = (url, alt)
    elif isinstance(raw_entities, dict):
        for key, entry in raw_entities.items():
            if not isinstance(entry, dict):
                continue
            mid = str(entry.get("media_id") or entry.get("id") or key or "").strip()
            url = _extract_media_url(entry)
            alt = str(entry.get("altText") or entry.get("alt") or "").strip()
            if mid and url:
                media_map[mid] = (url, alt)
    return media_map


def _render_x_atomic_block(
    block: dict[str, Any],
    entity_map: dict[str, dict[str, Any]],
    media_entities: dict[str, tuple[str, str]],
    *,
    image_url_mapper: ImageUrlMapper | None = None,
) -> list[str]:
    """解析 Draft.js atomic 块中的图片、富文本代码块、分割线与嵌入推文。"""
    raw_ranges = block.get("entityRanges")
    if not isinstance(raw_ranges, list):
        return []
    out: list[str] = []
    for er in raw_ranges:
        if not isinstance(er, dict) or er.get("key") is None:
            continue
        entity = entity_map.get(str(er["key"]))
        if not isinstance(entity, dict):
            continue
        etype = str(entity.get("type") or "").strip().upper()
        data = entity.get("data") if isinstance(entity.get("data"), dict) else {}

        if etype in {"MEDIA", "IMAGE"}:
            rendered_media = False
            media_items = data.get("mediaItems")
            if isinstance(media_items, list):
                for mi in media_items:
                    if not isinstance(mi, dict):
                        continue
                    mid = str(mi.get("mediaId") or mi.get("media_id") or mi.get("id") or "").strip()
                    direct_url = _extract_media_url(mi)
                    if mid and mid in media_entities:
                        url, ent_alt = media_entities[mid]
                        alt = str(mi.get("altText") or mi.get("alt") or ent_alt or "").strip()
                    elif direct_url:
                        url = direct_url
                        alt = str(mi.get("altText") or mi.get("alt") or "").strip()
                    else:
                        continue
                    photo_md = _format_photo_block(
                        {"url": url, "altText": alt},
                        image_url_mapper=image_url_mapper,
                    )
                    if photo_md:
                        out.append(photo_md)
                        rendered_media = True
            if not rendered_media:
                mid = str(data.get("mediaId") or data.get("media_id") or "").strip()
                if mid and mid in media_entities:
                    url, ent_alt = media_entities[mid]
                    photo_md = _format_photo_block(
                        {"url": url, "altText": data.get("altText") or data.get("alt") or ent_alt},
                        image_url_mapper=image_url_mapper,
                    )
                    if photo_md:
                        out.append(photo_md)
                        rendered_media = True
            if not rendered_media:
                photo_md = _format_photo_block(data, image_url_mapper=image_url_mapper)
                if photo_md:
                    out.append(photo_md)
        elif etype == "MARKDOWN":
            raw_md = str(
                data.get("markdown") or data.get("content") or data.get("text") or ""
            )
            cleaned_md = strip_invisible_and_normalize_newlines(raw_md).strip()
            if cleaned_md:
                out.append(cleaned_md)
        elif etype == "DIVIDER":
            out.append("---")
        elif etype in {"TWEET", "EMBEDDED_POST"}:
            tweet_url = safe_http_url(data.get("url"))
            if not tweet_url:
                tid = str(data.get("tweetId") or data.get("tweet_id") or data.get("id") or "")
                tid = tid.strip()
                if tid.isdigit():
                    tweet_url = f"https://x.com/i/web/status/{tid}"
            if tweet_url:
                safe_target = _escape_wechat_md_url(canonicalize_x_url(tweet_url))
                out.append(f"> [{safe_target}]({safe_target})")
    return out


def _join_x_article_blocks(entries: list[tuple[str, str]]) -> str:
    """将 X Article 块序列连接为规范 Markdown，使相邻列表项保持紧凑。"""
    if not entries:
        return ""
    parts: list[str] = [entries[0][1]]
    prev_kind = entries[0][0]
    for kind, text in entries[1:]:
        sep = "\n" if kind == "list" and prev_kind == "list" else "\n\n"
        parts.append(f"{sep}{text}")
        prev_kind = kind
    return "".join(parts)


def _extract_x_article_markdown(
    tweet: dict[str, Any],
    *,
    image_url_mapper: ImageUrlMapper | None = None,
) -> tuple[str, str] | None:
    """Extract (title, body_md) from an FxTwitter tweet.article object if present."""
    article = tweet.get("article")
    if not isinstance(article, dict):
        return None
    art_title = strip_invisible_and_normalize_newlines(str(article.get("title") or "")).strip()
    entries: list[tuple[str, str]] = []

    cover_url = _extract_media_url(article.get("cover_media"))
    if cover_url:
        cover_md = _format_photo_block(
            {"url": cover_url, "altText": "cover"},
            image_url_mapper=image_url_mapper,
        )
        if cover_md:
            entries.append(("block", cover_md))

    media_entities = _build_x_media_entities_map(article)
    content = article.get("content")
    if not (isinstance(content, dict) and isinstance(content.get("blocks"), list)):
        alt_content = article.get("content_state")
        if isinstance(alt_content, dict):
            content = alt_content
    entity_map = _normalize_entity_map(
        content.get("entityMap") if isinstance(content, dict) else None
    )

    ordered_counters: dict[int, int] = {}
    if isinstance(content, dict) and isinstance(content.get("blocks"), list):
        for block in content["blocks"]:
            if not isinstance(block, dict):
                continue
            btype = str(block.get("type") or "").lower()
            raw_text = str(block.get("text") or "")
            if btype != "ordered-list-item":
                ordered_counters.clear()

            if btype == "atomic":
                for atomic_md in _render_x_atomic_block(
                    block,
                    entity_map,
                    media_entities,
                    image_url_mapper=image_url_mapper,
                ):
                    entries.append(("block", atomic_md))
                continue
            if btype == "code-block":
                cleaned_code = raw_text.replace("\r\n", "\n").replace("\r", "\n")
                if cleaned_code.strip():
                    entries.append(("block", _format_code_block(cleaned_code)))
                continue
            if not raw_text.strip():
                continue
            formatted = strip_invisible_and_normalize_newlines(
                _apply_draftjs_formatting(raw_text, block, entity_map)
            ).strip()
            if not formatted:
                continue
            if btype in {"header-one", "header"}:
                entries.append(("block", f"## {formatted}"))
            elif btype in {"header-two", "sub-header"}:
                entries.append(("block", f"### {formatted}"))
            elif btype == "header-three":
                entries.append(("block", f"#### {formatted}"))
            elif btype == "header-four":
                entries.append(("block", f"##### {formatted}"))
            elif btype in {"header-five", "header-six"}:
                entries.append(("block", f"###### {formatted}"))
            elif btype == "blockquote":
                quoted = "\n".join(
                    f"> {line}" if line.strip() else ">" for line in formatted.splitlines()
                )
                entries.append(("block", quoted))
            elif btype == "unordered-list-item":
                raw_depth = block.get("depth")
                depth = max(0, min(6, raw_depth)) if isinstance(raw_depth, int) else 0
                entries.append(("list", f"{'  ' * depth}- {formatted}"))
            elif btype == "ordered-list-item":
                raw_depth = block.get("depth")
                depth = max(0, min(6, raw_depth)) if isinstance(raw_depth, int) else 0
                for existing_depth in [d for d in ordered_counters if d > depth]:
                    del ordered_counters[existing_depth]
                next_num = ordered_counters.get(depth, 0) + 1
                ordered_counters[depth] = next_num
                entries.append(("list", f"{'  ' * depth}{next_num}. {formatted}"))
            else:
                entries.append(("block", formatted))
    if not entries:
        preview = strip_invisible_and_normalize_newlines(
            str(article.get("preview_text") or "")
        ).strip()
        if preview:
            entries.append(("block", preview))
    if not entries:
        return None
    return art_title, _join_x_article_blocks(entries)


def _format_fxtwitter_tweet(
    tweet: dict[str, Any],
    *,
    image_url_mapper: ImageUrlMapper | None = None,
) -> tuple[str, str, str, dict[str, Any]] | None:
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

    article_data = _extract_x_article_markdown(tweet, image_url_mapper=image_url_mapper)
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
        quote_segments: list[str] = []
        if q_text:
            prefix = f"@{q_handle}: " if q_handle else ""
            quote_segments.append(f"{prefix}{q_text}")
        elif q_handle:
            quote_segments.append(f"@{q_handle}:")
        q_media = quote_obj.get("media") if isinstance(quote_obj.get("media"), dict) else {}
        q_photos = q_media.get("photos")
        if isinstance(q_photos, list):
            for q_photo in q_photos:
                if isinstance(q_photo, dict):
                    q_photo_md = _format_photo_block(q_photo, image_url_mapper=image_url_mapper)
                    if q_photo_md:
                        quote_segments.append(q_photo_md)
        if quote_segments:
            combined_quote = "\n\n".join(quote_segments)
            quoted_lines = "\n".join(
                f"> {line}" if line.strip() else ">" for line in combined_quote.splitlines()
            )
            parts.append(quoted_lines)

    media = tweet.get("media") if isinstance(tweet.get("media"), dict) else {}
    for photo in (media.get("photos") or []) if isinstance(media.get("photos"), list) else []:
        if isinstance(photo, dict):
            photo_md = _format_photo_block(photo, image_url_mapper=image_url_mapper)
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


def _x_tags_for_content_kind(content_kind: str) -> list[str]:
    return ["x-article"] if content_kind == "x_article" else ["x-post"]


def extract_x_payload_to_markdown(
    payload: dict[str, Any],
    *,
    canonical_url: str,
    image_url_mapper: ImageUrlMapper | None = None,
    fetcher: str = "x-client-json",
) -> tuple[str, str, dict[str, Any]] | None:
    """将 FxTwitter/vxTwitter JSON 载荷纯解析为 (标题, 规范化 Markdown, 元数据)。"""
    if not isinstance(payload, dict):
        return None

    # 1. FxTwitter thread[] 结构
    raw_thread = payload.get("thread")
    if isinstance(raw_thread, list) and raw_thread:
        formatted_items = [
            item
            for t in raw_thread
            if isinstance(t, dict)
            and (item := _format_fxtwitter_tweet(t, image_url_mapper=image_url_mapper)) is not None
        ]
        if formatted_items:
            first_title, _, _, extra = formatted_items[0]
            bodies = [b for _, b, _, _ in formatted_items]
            if len(bodies) > 1:
                extra["content_kind"] = "x_thread"
                extra["tweet_count"] = len(bodies)
            content_kind = str(extra.get("content_kind") or "x_post")
            merged_meta: dict[str, Any] = {
                "source_url": canonical_url,
                "fetcher": fetcher,
                "tags": _x_tags_for_content_kind(content_kind),
                **extra,
            }
            md = normalize_to_markdown(
                "\n\n---\n\n".join(bodies),
                title=first_title,
                fmt="markdown",
                metadata=merged_meta,
                ensure_heading=True,
            )
            return first_title, md, merged_meta

    # 2. FxTwitter tweet 包裹结构
    single = payload.get("tweet")
    if isinstance(single, dict):
        fmt_single = _format_fxtwitter_tweet(single, image_url_mapper=image_url_mapper)
        if fmt_single is not None:
            title, body_md, _, extra = fmt_single
            content_kind = str(extra.get("content_kind") or "x_post")
            merged_meta = {
                "source_url": canonical_url,
                "fetcher": fetcher,
                "tags": _x_tags_for_content_kind(content_kind),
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

    # 3. 直接传入 FxTwitter 单推字典（如包含 article / author / media）
    if any(k in payload for k in ("article", "author", "media", "quote")):
        fmt_direct = _format_fxtwitter_tweet(payload, image_url_mapper=image_url_mapper)
        if fmt_direct is not None:
            title, body_md, _, extra = fmt_direct
            content_kind = str(extra.get("content_kind") or "x_post")
            merged_meta = {
                "source_url": canonical_url,
                "fetcher": fetcher,
                "tags": _x_tags_for_content_kind(content_kind),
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

    # 4. vxTwitter 单推 JSON 结构
    vx_text = strip_invisible_and_normalize_newlines(str(payload.get("text") or "")).strip()
    if vx_text:
        user_name = strip_invisible_and_normalize_newlines(
            str(payload.get("user_name") or "")
        ).strip()
        screen_name = strip_invisible_and_normalize_newlines(
            str(payload.get("user_screen_name") or "")
        ).strip()
        author_label = (
            f"{user_name} (@{screen_name})"
            if user_name and screen_name
            else (f"@{screen_name}" if screen_name else user_name or "X Author")
        )
        vx_parts = [vx_text]
        media_ext = payload.get("media_extended")
        if isinstance(media_ext, list):
            for item in media_ext:
                if (
                    isinstance(item, dict)
                    and str(item.get("type") or "").lower() == "image"
                ):
                    photo_md = _format_photo_block(item, image_url_mapper=image_url_mapper)
                    if photo_md:
                        vx_parts.append(photo_md)
        snippet = re.sub(r"\s+", " ", vx_text)[:48].strip()
        title = f"{author_label}: {snippet}" if snippet else author_label
        created_at = strip_invisible_and_normalize_newlines(
            str(payload.get("date") or "")
        ).strip()
        extra = {"author": author_label, "content_kind": "x_post"}
        if created_at:
            extra["published_time"] = created_at
        merged_meta = {
            "source_url": canonical_url,
            "fetcher": fetcher,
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

    return None


_X_SUBSTANTIVE_BODY_MIN_LEN = 600


def _is_x_blocked_response(text: str) -> bool:
    """判断 X / Twitter 的 Jina Reader 返回或页面文本是否为登录墙或错误脏页。"""
    raw = text or ""
    lowered = raw.lower()
    envelope, body = _parse_jina_envelope(raw)
    stripped_body = body.strip()
    source_url = str(envelope.get("jina_url_source") or "").lower()
    if any(marker in source_url for marker in _X_BLOCKED_URL_MARKERS):
        return True
    if len(stripped_body) < _X_SUBSTANTIVE_BODY_MIN_LEN:
        if any(marker in lowered for marker in _X_BLOCKED_URL_MARKERS):
            return True
        if any(marker in lowered for marker in _X_BLOCKED_TEXT_MARKERS):
            return True
    title_l = str(envelope.get("title") or "").strip().lower()
    if title_l in _X_GENERIC_TITLES and len(stripped_body) < 300:
        return True
    return len(stripped_body) < 40 and ("x.com" in lowered or "twitter.com" in lowered)


def _is_x_noise_img(url: str) -> bool:
    lowered = (url or "").lower()
    return any(marker in lowered for marker in _X_NOISE_IMG_MARKERS)


def _extract_x_html_img_src(
    tag: Tag,
    image_url_mapper: ImageUrlMapper | None = None,
) -> str:
    for attr in ("data-src", "src"):
        resolved = _normalize_wechat_img_url(tag.get(attr))
        if resolved and not _is_x_noise_img(resolved):
            return _resolve_mapped_image_url(resolved, image_url_mapper)
    return ""


def _render_x_html_blocks(
    container: Tag,
    *,
    image_url_mapper: ImageUrlMapper | None = None,
) -> list[str]:
    """将 X Articles 或推文 DOM 容器转换为规范 Markdown 块列表。"""
    blocks: list[str] = []
    inline_buf: list[str] = []

    def _x_mapper(url: str) -> str:
        if _is_x_noise_img(url):
            return ""
        return _resolve_mapped_image_url(url, image_url_mapper)

    def _render_inline(node: Any) -> str:
        if isinstance(node, Comment):
            return ""
        if isinstance(node, NavigableString):
            text = strip_invisible_and_normalize_newlines(str(node)).replace("\xa0", " ")
            return re.sub(r"[ \t\n]+", " ", text)
        if not isinstance(node, Tag):
            return ""
        name = node.name.lower()
        if name in _WECHAT_SKIP_TAGS or _is_wechat_display_none(node):
            return ""
        if name == "br":
            return "\n"
        if name == "a":
            label = _clean_wechat_inline_ws("".join(_render_inline(c) for c in node.children))
            href = safe_http_url(node.get("href"))
            if href:
                return f"[{label or href}]({_escape_wechat_md_url(href)})"
            return label
        if name == "img":
            src = _extract_x_html_img_src(node, image_url_mapper=image_url_mapper)
            if not src:
                return ""
            alt = _clean_wechat_md_alt(node.get("alt"))
            return f"![{alt}]({_escape_wechat_md_url(src)})"
        if name == "code":
            code_text = re.sub(r"\s+", " ", node.get_text("")).strip()
            if not code_text:
                return ""
            return f"`` {code_text} ``" if "`" in code_text else f"`{code_text}`"
        if name in {"strong", "b"}:
            inner = _clean_wechat_inline_ws("".join(_render_inline(c) for c in node.children))
            return f"**{inner}**" if inner else ""
        if name in {"em", "i"}:
            inner = _clean_wechat_inline_ws("".join(_render_inline(c) for c in node.children))
            return f"*{inner}*" if inner else ""
        if name in {"del", "s"}:
            inner = _clean_wechat_inline_ws("".join(_render_inline(c) for c in node.children))
            return f"~~{inner}~~" if inner else ""
        return "".join(_render_inline(c) for c in node.children)

    def _flush_inline() -> None:
        if not inline_buf:
            return
        text = _clean_wechat_inline_ws("".join(inline_buf))
        inline_buf.clear()
        if text:
            blocks.append(text)

    for child in container.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            inline_buf.append(_render_inline(child))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in _WECHAT_SKIP_TAGS or _is_wechat_display_none(child):
            continue
        if name == "pre":
            _flush_inline()
            code_md = _render_wechat_code_block(child)
            if code_md:
                blocks.append(code_md)
            continue
        if name in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            _flush_inline()
            text = _clean_wechat_inline_ws(
                "".join(_render_inline(c) for c in child.children)
            ).replace("\n", " ").strip()
            if text:
                level = min(6, max(2, int(name[1])))
                blocks.append(f"{'#' * level} {text}")
            continue
        if name == "hr":
            _flush_inline()
            blocks.append("---")
            continue
        if name == "blockquote":
            _flush_inline()
            inner_blocks = _render_x_html_blocks(child, image_url_mapper=image_url_mapper)
            raw_quote = "\n\n".join(inner_blocks).strip()
            if raw_quote:
                quoted = "\n".join(
                    f"> {line}" if line.strip() else ">" for line in raw_quote.splitlines()
                )
                blocks.append(quoted)
            continue
        if name in {"ul", "ol"}:
            _flush_inline()
            items: list[str] = []
            for idx, li in enumerate(child.find_all("li", recursive=False), start=1):
                item_text = _clean_wechat_inline_ws(
                    "".join(_render_inline(c) for c in li.children)
                ).replace("\n", " ").strip()
                if item_text:
                    prefix = f"{idx}." if name == "ol" else "-"
                    items.append(f"{prefix} {item_text}")
            if items:
                blocks.append("\n".join(items))
            continue
        if name == "table":
            _flush_inline()
            table_md = _render_wechat_table(child, image_url_mapper=_x_mapper)
            if table_md:
                blocks.append(table_md)
            continue
        if name == "img":
            _flush_inline()
            src = _extract_x_html_img_src(child, image_url_mapper=image_url_mapper)
            if src:
                alt = _clean_wechat_md_alt(child.get("alt"))
                blocks.append(f"![{alt}]({_escape_wechat_md_url(src)})")
            continue
        if name == "p":
            _flush_inline()
            text = _clean_wechat_inline_ws("".join(_render_inline(c) for c in child.children))
            if text:
                blocks.append(text)
            continue
        if name in _WECHAT_BLOCK_TAGS:
            _flush_inline()
            if _has_wechat_block_descendant(child):
                blocks.extend(_render_x_html_blocks(child, image_url_mapper=image_url_mapper))
            else:
                text = _clean_wechat_inline_ws("".join(_render_inline(c) for c in child.children))
                if text:
                    blocks.append(text)
            continue
        inline_buf.append(_render_inline(child))

    _flush_inline()
    return blocks


def extract_x_article_from_html(
    html_text: str,
    *,
    final_url: str,
    canonical_url: str,
    diag: dict[str, Any] | None = None,
    image_url_mapper: ImageUrlMapper | None = None,
) -> tuple[str, str, dict[str, Any]] | None:
    """解析移动端受控网页视图抽取的 X / X Articles 完整页面 DOM，并严格拦截登录墙。"""
    lowered_final = (final_url or "").lower()
    if any(marker in lowered_final for marker in _X_BLOCKED_URL_MARKERS):
        if diag is not None:
            diag["reason"] = "x_login_wall"
        return None

    soup = BeautifulSoup(html_text or "", "html.parser")
    if soup.select_one('input[autocomplete="username"], form[action*="login"]'):
        article_probe = soup.select_one(
            '[data-testid="twitterArticleReadView"], [data-testid="longformRichTextComponent"]'
        )
        if article_probe is None:
            if diag is not None:
                diag["reason"] = "x_login_wall"
            return None

    article_root = soup.select_one(
        '[data-testid="twitterArticleReadView"], [data-testid="longformRichTextComponent"]'
    )
    tweet_nodes = soup.select('article[data-testid="tweet"]')
    is_article_view = article_root is not None or _is_x_article_url(canonical_url)

    container: Tag | None = None
    content_kind = "x_post"
    if article_root is not None:
        rich_body = article_root.select_one('[data-testid="longformRichTextComponent"]')
        container = rich_body if rich_body is not None else article_root
        content_kind = "x_article"
    elif tweet_nodes:
        container = tweet_nodes[0]
        content_kind = "x_article" if is_article_view else "x_post"
    else:
        container = soup.select_one("main article") or soup.select_one("article")
        if container is not None and is_article_view:
            content_kind = "x_article"

    if container is None:
        body_text = (
            soup.body.get_text(" ", strip=True) if soup.body else soup.get_text(" ", strip=True)
        )
        if diag is not None:
            diag["reason"] = (
                "x_login_wall"
                if any(marker in body_text.lower() for marker in _X_BLOCKED_TEXT_MARKERS)
                else "missing_content"
            )
            diag["page_title"] = (
                soup.title.string.strip()[:120] if soup.title and soup.title.string else ""
            )
            diag["body_snippet"] = re.sub(r"\s+", " ", body_text)[:160]
        return None

    # 提取标题、作者、发布时间与封面图（在清理噪声节点前读取元信息）。
    title = ""
    title_el = soup.select_one('[data-testid="twitterArticleTitle"]') or container.find("h1")
    if title_el is not None:
        title = strip_invisible_and_normalize_newlines(title_el.get_text(" ", strip=True)).strip()
        if title_el.parent is not None and title_el.name.lower() == "h1":
            title_el.decompose()
    if not title or title.lower() in _X_GENERIC_TITLES:
        og_title = soup.select_one('meta[property="og:title"]')
        if og_title is not None and og_title.get("content"):
            cand = strip_invisible_and_normalize_newlines(str(og_title["content"])).strip()
            cand = re.sub(r"\s*/\s*(?:X|Twitter)\s*$", "", cand).strip()
            if cand and cand.lower() not in _X_GENERIC_TITLES:
                title = cand
    if (not title or title.lower() in _X_GENERIC_TITLES) and soup.title and soup.title.string:
        cand = strip_invisible_and_normalize_newlines(soup.title.string).strip()
        cand = re.sub(r"\s*/\s*(?:X|Twitter)\s*$", "", cand).strip()
        if cand and cand.lower() not in _X_GENERIC_TITLES:
            title = cand

    author_label = ""
    user_name_el = soup.select_one('[data-testid="User-Name"]')
    if user_name_el is not None:
        author_label = strip_invisible_and_normalize_newlines(
            re.sub(r"\s+", " ", user_name_el.get_text(" ", strip=True))
        ).strip()
    if not author_label:
        meta_author = soup.select_one('meta[name="author"]')
        if meta_author is not None and meta_author.get("content"):
            author_label = strip_invisible_and_normalize_newlines(
                str(meta_author["content"])
            ).strip()
    if not author_label:
        status_info = _parse_x_status_url(canonical_url)
        if status_info and status_info[0] != "i":
            author_label = f"@{status_info[0]}"

    published_time = ""
    time_el = container.find("time") or soup.find("time")
    if time_el is not None and time_el.get("datetime"):
        published_time = strip_invisible_and_normalize_newlines(str(time_el["datetime"])).strip()
    if not published_time:
        meta_pub = soup.select_one('meta[property="article:published_time"]')
        if meta_pub is not None and meta_pub.get("content"):
            published_time = strip_invisible_and_normalize_newlines(
                str(meta_pub["content"])
            ).strip()

    cover_md = ""
    cover_img = soup.select_one('[data-testid="twitterArticleCoverImage"] img')
    if cover_img is not None:
        cover_src = _extract_x_html_img_src(cover_img, image_url_mapper=image_url_mapper)
        if cover_src:
            cover_md = f"![cover]({_escape_wechat_md_url(cover_src)})"
    if not cover_md:
        og_img = soup.select_one('meta[property="og:image"]')
        if og_img is not None and og_img.get("content"):
            raw_og = _normalize_wechat_img_url(str(og_img["content"]))
            if raw_og and not _is_x_noise_img(raw_og):
                mapped_og = _resolve_mapped_image_url(raw_og, image_url_mapper)
                cover_md = f"![cover]({_escape_wechat_md_url(mapped_og)})"

    # 清除页面交互按钮、操作栏等噪声节点，避免污染正文 Markdown。
    for selector in _X_HTML_NOISE_SELECTORS:
        for noise in container.select(selector):
            noise.decompose()

    if len(tweet_nodes) > 1 and article_root is None:
        content_kind = "x_thread"
        thread_parts: list[str] = []
        for idx, tnode in enumerate(tweet_nodes):
            if idx > 0:
                for selector in _X_HTML_NOISE_SELECTORS:
                    for noise in tnode.select(selector):
                        noise.decompose()
            part_blocks = _render_x_html_blocks(tnode, image_url_mapper=image_url_mapper)
            if part_blocks:
                thread_parts.append("\n\n".join(part_blocks))
        body_md = "\n\n---\n\n".join(thread_parts).strip()
    else:
        body_blocks = _render_x_html_blocks(container, image_url_mapper=image_url_mapper)
        if cover_md and not any(cover_md in blk for blk in body_blocks[:2]):
            body_blocks.insert(0, cover_md)
        body_md = "\n\n".join(body_blocks).strip()

    if not body_md or (
        len(body_md) < _X_SUBSTANTIVE_BODY_MIN_LEN
        and any(marker in body_md.lower() for marker in _X_BLOCKED_TEXT_MARKERS)
    ):
        if diag is not None:
            diag["reason"] = "x_login_wall"
        return None

    resolved_canonical = canonicalize_x_url(canonical_url)
    resolved_title = title or (f"{author_label} · X Article" if author_label else "X 文章")
    merged_meta: dict[str, Any] = {
        "source_url": resolved_canonical,
        "fetcher": "x-client-html",
        "content_kind": content_kind,
        "tags": _x_tags_for_content_kind(content_kind),
    }
    if author_label:
        merged_meta["author"] = author_label
    if published_time:
        merged_meta["published_time"] = published_time

    md = normalize_to_markdown(
        body_md,
        title=resolved_title,
        fmt="markdown",
        metadata=merged_meta,
        ensure_heading=True,
    )
    return resolved_title, md, merged_meta


_extract_x_article_from_html = extract_x_article_from_html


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
                fetcher_name = (
                    "fxtwitter-thread"
                    if isinstance(thread_data.get("thread"), list) and thread_data.get("thread")
                    else "fxtwitter-status"
                )
                extracted = extract_x_payload_to_markdown(
                    thread_data,
                    canonical_url=canonical_url,
                    fetcher=fetcher_name,
                )
                if extracted is not None:
                    return extracted

            # 2. FxTwitter legacy /{handle}/status/{id}
            fx_data = self._get_json(
                client, f"https://api.fxtwitter.com/{handle}/status/{status_id}"
            )
            if fx_data and isinstance(fx_data.get("tweet"), dict):
                extracted = extract_x_payload_to_markdown(
                    fx_data,
                    canonical_url=canonical_url,
                    fetcher="fxtwitter-status",
                )
                if extracted is not None:
                    return extracted

            # 3. vxTwitter fallback
            vx_data = self._get_json(
                client, f"https://api.vxtwitter.com/{handle}/status/{status_id}"
            )
            if vx_data:
                extracted = extract_x_payload_to_markdown(
                    vx_data,
                    canonical_url=canonical_url,
                    fetcher="vxtwitter",
                )
                if extracted is not None:
                    return extracted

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

    def _fetch_wechat_article(
        self,
        fetch_url: str,
        canonical_url: str,
        *,
        diag: dict[str, Any] | None = None,
    ) -> tuple[str, str, dict[str, Any]] | None:
        """Fetch and extract a WeChat Official Account article directly as clean Markdown."""
        bounded_timeout = min(float(self.timeout), _WECHAT_FETCH_MAX_TIMEOUT)
        wechat_max_bytes = (
            max(self.max_bytes, _WECHAT_HTML_MAX_BYTES)
            if self.max_bytes >= _DEFAULT_MAX_BYTES
            else self.max_bytes
        )
        headers = {
            "User-Agent": _WECHAT_USER_AGENT,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,image/apng,*/*;q=0.8"
            ),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Cache-Control": "max-age=0",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
        }
        try:
            with (
                httpx.Client(
                    timeout=httpx.Timeout(bounded_timeout, connect=min(bounded_timeout, 10.0)),
                    transport=self.transport,
                    follow_redirects=True,
                    headers=headers,
                ) as client,
                client.stream("GET", fetch_url) as response,
            ):
                if response.status_code != 200:
                    if diag is not None:
                        diag["reason"] = f"http_{response.status_code}"
                    final_parsed = urlparse(str(response.url))
                    logger.warning(
                        "WeChat direct fetch non-200: status=%s final_host=%s final_path=%s url=%s",
                        response.status_code,
                        final_parsed.hostname,
                        final_parsed.path,
                        canonical_url,
                    )
                    return None
                raw = bytearray()
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > wechat_max_bytes:
                        raise UrlFetchError(
                            f"WeChat article HTML for {canonical_url} exceeds max_bytes "
                            f"({wechat_max_bytes})."
                        )
                encoding = response.encoding or "utf-8"
                try:
                    codecs.lookup(encoding)
                except LookupError:
                    encoding = "utf-8"
                html_text = raw.decode(encoding, errors="replace")
                final_url = str(response.url)
                status_code = response.status_code
                content_type = response.headers.get("content-type", "")
                retkey = response.headers.get("retkey", "")
                logicret = response.headers.get("logicret", "")
        except UrlFetchError:
            raise
        except httpx.RequestError as exc:
            if diag is not None:
                diag["reason"] = f"request_error:{type(exc).__name__}"
            logger.warning(
                "WeChat direct fetch request error: err=%s(%s) url=%s",
                type(exc).__name__,
                exc,
                canonical_url,
            )
            return None

        extracted = _extract_wechat_article_from_html(
            html_text,
            final_url=final_url,
            canonical_url=canonical_url,
            diag=diag,
        )
        if extracted is None:
            final_parsed = urlparse(final_url)
            logger.warning(
                "WeChat direct fetch unparsed: reason=%s status=%s final_host=%s final_path=%s "
                "bytes=%d content_type=%r retkey=%r logicret=%r title=%r snippet=%r url=%s",
                (diag or {}).get("reason", "unknown"),
                status_code,
                final_parsed.hostname,
                final_parsed.path,
                len(raw),
                content_type,
                retkey,
                logicret,
                (diag or {}).get("page_title", ""),
                (diag or {}).get("body_snippet", ""),
                canonical_url,
            )
        return extracted

    @staticmethod
    def _format_wechat_fetch_error(wx_diag: dict[str, Any]) -> str:
        reason = str(wx_diag.get("reason") or "")
        if reason in {"captcha_url", "captcha_text"}:
            detail = "微信安全验证 wappoc_appmsgcaptcha"
        elif reason:
            detail = f"微信访问受限或解析失败：{reason}"
        else:
            detail = "微信触发了访问验证或网络受限"
        return (
            f"无法免登录读取该微信公众号文章（{detail}）。"
            "请在微信中打开文章后复制正文，点击「手动粘贴全文」或通过「文本内容」"
            "收录并同步至 Google Drive。"
        )

    def fetch(self, url: str) -> tuple[str, str, dict[str, Any]]:
        """Fetch a URL and return (title, markdown, metadata)."""
        cleaned_url, fallback_title = _validate_url(url, allow_private=self.allow_private)

        x_info = _parse_x_status_url(cleaned_url)
        if x_info is not None:
            x_result = self._fetch_x_status(*x_info)
            if x_result is not None:
                return x_result

        wx_info = _parse_wechat_article_url(cleaned_url)
        wx_diag: dict[str, Any] = {}
        if wx_info is not None:
            wx_result = self._fetch_wechat_article(*wx_info, diag=wx_diag)
            if wx_result is not None:
                return wx_result
            if wx_diag.get("reason") in {"captcha_url", "captcha_text"}:
                raise UrlFetchError(self._format_wechat_fetch_error(wx_diag))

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
            if wx_info is not None:
                logger.warning(
                    "WeChat Jina fallback failed: direct_reason=%s jina_reason=%s url=%s",
                    wx_diag.get("reason", "none"),
                    f"http_{status}",
                    wx_info[1],
                )
                raise UrlFetchError(self._format_wechat_fetch_error(wx_diag)) from exc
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
            if wx_info is not None:
                logger.warning(
                    "WeChat Jina fallback failed: direct_reason=%s jina_reason=%s url=%s",
                    wx_diag.get("reason", "none"),
                    f"request_error:{type(exc).__name__}",
                    wx_info[1],
                )
                raise UrlFetchError(self._format_wechat_fetch_error(wx_diag)) from exc
            raise UrlFetchError(
                f"Failed to fetch {cleaned_url} via Jina Reader: {exc}"
            ) from exc

        if (x_info is not None or _is_x_article_url(cleaned_url)) and _is_x_blocked_response(
            response_text
        ):
            raise UrlFetchError(
                "无法免登录读取该 X 链接（页面返回登录墙或错误提示）。"
                "请在 X App 中全选复制正文后，直接分享或粘贴文本收录到 doc-tor。"
            )

        if wx_info is not None and _is_wechat_blocked_response(response_text):
            logger.warning(
                "WeChat Jina fallback failed: direct_reason=%s jina_reason=%s url=%s",
                wx_diag.get("reason", "none"),
                "blocked_response",
                wx_info[1],
            )
            raise UrlFetchError(self._format_wechat_fetch_error(wx_diag))

        envelope, raw_markdown = _parse_jina_envelope(response_text)
        if wx_info is not None:
            wx_title = envelope.get("title") or _derive_title(raw_markdown, fallback_title)
            wx_meta: dict[str, Any] = {
                "source_url": wx_info[1],
                "fetcher": "jina-reader",
                "content_kind": "wechat_article",
                "tags": ["wechat-article"],
            }
            if "jina_url_source" in envelope:
                wx_meta["jina_url_source"] = envelope["jina_url_source"]
            if "published_time" in envelope:
                wx_meta["published_time"] = envelope["published_time"]
            wx_md = normalize_to_markdown(
                raw_markdown,
                title=wx_title,
                fmt="markdown",
                metadata=wx_meta,
                ensure_heading=True,
            )
            return wx_title, wx_md, wx_meta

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
