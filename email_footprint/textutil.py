from __future__ import annotations

import re
from html.parser import HTMLParser

from email_footprint.redact import redact

_BASE64_BLOB = re.compile(r"[A-Za-z0-9+/]{100,}={0,2}")
_WHITESPACE = re.compile(r"\s+")


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        name = tag.lower()
        if name in {"script", "style"}:
            self.skip += 1
        if name in {"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style"} and self.skip:
            self.skip -= 1

    def handle_data(self, data: str) -> None:
        if self.skip == 0:
            self.parts.append(data)


def decode_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for trim in range(1, 4):
        if trim >= len(raw):
            break
        try:
            return raw[:-trim].decode("utf-8")
        except UnicodeDecodeError:
            continue
    for encoding in ("cp1253", "iso-8859-7", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def looks_like_html(text: str) -> bool:
    sample = text[:1500].lower()
    return any(marker in sample for marker in ("<html", "<body", "<div", "<table", "<p", "<!doctype html"))


def html_to_text(html: str) -> str:
    parser = _HTMLText()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)
    return "".join(parser.parts)


def visible_text(raw: bytes) -> str:
    if not raw:
        return ""
    text = _BASE64_BLOB.sub(" ", decode_bytes(raw))
    if looks_like_html(text):
        text = html_to_text(text)
    text = _WHITESPACE.sub(" ", text).strip()
    return text[:20000]


def clean_subject(subject: str) -> str:
    collapsed = _WHITESPACE.sub(" ", subject or "").strip()
    return redact(collapsed)[:300]
