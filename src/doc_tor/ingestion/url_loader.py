"""URL ingestion loader backed by Jina Reader, no-login X/Twitter, and WeChat MP support."""

from __future__ import annotations

import codecs
import html
import ipaddress
import logging
import re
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


def _extract_wechat_img_src(tag: Tag) -> str:
    for attr in ("data-src", "data-original", "data-actualsrc", "src"):
        resolved = _normalize_wechat_img_url(tag.get(attr))
        if resolved:
            return resolved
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


def _render_wechat_inline_node(node: Any) -> str:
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
            "".join(_render_wechat_inline_node(c) for c in node.children)
        )
        href = safe_http_url(node.get("href"))
        if href:
            return f"[{label or href}]({_escape_wechat_md_url(href)})"
        return label
    if name == "img":
        src = _extract_wechat_img_src(node)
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
            "".join(_render_wechat_inline_node(c) for c in node.children)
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
            "".join(_render_wechat_inline_node(c) for c in node.children)
        )
        return f"*{inner}*" if inner else ""
    if name in {"del", "s"}:
        inner = _clean_wechat_inline_ws(
            "".join(_render_wechat_inline_node(c) for c in node.children)
        )
        return f"~~{inner}~~" if inner else ""
    return "".join(_render_wechat_inline_node(c) for c in node.children)


def _render_wechat_inline_html(tag: Tag) -> str:
    return _clean_wechat_inline_ws("".join(_render_wechat_inline_node(c) for c in tag.children))


def _render_wechat_table(table: Tag) -> str:
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        cells = [
            _render_wechat_inline_html(cell).replace("\n", " ").replace("|", "\\|")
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


def _render_wechat_blocks(container: Tag, heading_offset: int = 0) -> list[str]:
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
            inline_buf.append(_render_wechat_inline_node(child))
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
            text = _render_wechat_inline_html(child).replace("\n", " ").strip()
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
            inner_blocks = _render_wechat_blocks(child, heading_offset=heading_offset)
            raw_quote = "\n\n".join(inner_blocks).strip() or _render_wechat_inline_html(child)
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
                item_text = _render_wechat_inline_html(li).replace("\n", " ").strip()
                if not item_text:
                    continue
                prefix = f"{idx}." if name == "ol" else "-"
                items.append(f"{prefix} {item_text}")
            if items:
                blocks.append("\n".join(items))
            continue
        if name == "table":
            _flush_inline()
            table_md = _render_wechat_table(child)
            if table_md:
                blocks.append(table_md)
            continue
        if name == "p":
            _flush_inline()
            text = _render_wechat_inline_html(child)
            if text:
                blocks.append(text)
            continue
        if name == "img":
            _flush_inline()
            src = _extract_wechat_img_src(child)
            if src:
                alt = _clean_wechat_md_alt(child.get("alt"))
                blocks.append(f"![{alt}]({_escape_wechat_md_url(src)})")
            continue
        if name in _WECHAT_BLOCK_TAGS or (name == "span" and _has_wechat_block_descendant(child)):
            _flush_inline()
            if _has_wechat_block_descendant(child):
                blocks.extend(_render_wechat_blocks(child, heading_offset=heading_offset))
            else:
                text = _render_wechat_inline_html(child)
                if text:
                    blocks.append(text)
            continue
        inline_buf.append(_render_wechat_inline_node(child))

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
        blocks = _render_wechat_blocks(content_el, heading_offset=heading_offset)

    if not blocks:
        if image_desc_el is not None:
            desc_blocks = _render_wechat_blocks(image_desc_el, heading_offset=0)
            blocks.extend(desc_blocks)
        if not blocks and description:
            blocks.append(description)
        og_image = soup.select_one('meta[property="og:image"]')
        if og_image is not None and og_image.get("content"):
            img_url = _normalize_wechat_img_url(str(og_image["content"]))
            if img_url:
                blocks.append(f"![cover]({_escape_wechat_md_url(img_url)})")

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
