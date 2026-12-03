"""Safe rich-text resume content handling shared by editor and exporters."""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit

_ALLOWED_TAGS = {
    "p", "div", "br", "hr", "strong", "b", "em", "i", "u", "s",
    "ul", "ol", "li", "h1", "h2", "h3", "blockquote", "span", "a", "font",
}
_VOID_TAGS = {"br", "hr"}
_ALLOWED_COLORS = re.compile(r"^(#[0-9a-fA-F]{3,8}|[a-zA-Z]{1,20}|rgb\([0-9%,. ]+\))$")
_ALLOWED_FONT = re.compile(r"^[A-Za-z0-9 ,\-]{1,50}$")
_ALLOWED_SIZE = re.compile(r"^(?:[0-9]+(?:\.[0-9]+)?(?:px|pt|em|rem|%))$")


def _safe_style(value: str) -> str:
    kept = []
    for declaration in (value or "").split(";"):
        if ":" not in declaration:
            continue
        name, raw = declaration.split(":", 1)
        name, raw = name.strip().lower(), raw.strip()
        if name in {"color", "background-color"} and _ALLOWED_COLORS.fullmatch(raw):
            kept.append(f"{name}:{raw}")
        elif name == "font-family" and _ALLOWED_FONT.fullmatch(raw):
            kept.append(f"{name}:{raw}")
        elif name == "font-size" and _ALLOWED_SIZE.fullmatch(raw):
            kept.append(f"{name}:{raw}")
        elif name == "text-align" and raw.lower() in {"left", "center", "right", "justify"}:
            kept.append(f"{name}:{raw.lower()}")
    return ";".join(kept)


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output: list[str] = []
        self.stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag not in _ALLOWED_TAGS:
            return
        attr_map = dict(attrs)
        safe_attrs = []
        if tag == "a":
            href = (attr_map.get("href") or "").strip()
            scheme = urlsplit(href).scheme.lower()
            if scheme in {"http", "https", "mailto", "tel"}:
                safe_attrs.append(f'href="{escape(href, quote=True)}"')
                safe_attrs.append('rel="noopener noreferrer"')
                safe_attrs.append('target="_blank"')
        if tag in {"span", "p", "div", "h1", "h2", "h3", "font"}:
            style = _safe_style(attr_map.get("style", ""))
            if style:
                safe_attrs.append(f'style="{escape(style, quote=True)}"')
        if tag == "font":
            color = attr_map.get("color", "")
            face = attr_map.get("face", "")
            size = attr_map.get("size", "")
            if _ALLOWED_COLORS.fullmatch(color):
                safe_attrs.append(f'color="{escape(color, quote=True)}"')
            if _ALLOWED_FONT.fullmatch(face):
                safe_attrs.append(f'face="{escape(face, quote=True)}"')
            if size.isdigit() and 1 <= int(size) <= 7:
                safe_attrs.append(f'size="{size}"')
        if tag == "hr" and (attr_map.get("class") == "page-break" or attr_map.get("data-page-break") == "true"):
            safe_attrs.append('data-page-break="true"')
        self.output.append("<" + tag + (" " + " ".join(safe_attrs) if safe_attrs else "") + ">")
        if tag not in _VOID_TAGS:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag not in self.stack:
            return
        index = len(self.stack) - 1 - self.stack[::-1].index(tag)
        for open_tag in reversed(self.stack[index:]):
            self.output.append(f"</{open_tag}>")
        del self.stack[index:]

    def handle_data(self, data):
        self.output.append(escape(data))

    def handle_entityref(self, name):
        self.output.append(f"&amp;{escape(name)};")

    def handle_charref(self, name):
        self.output.append(f"&amp;#{escape(name)};")

    def result(self) -> str:
        for tag in reversed(self.stack):
            self.output.append(f"</{tag}>")
        self.stack.clear()
        return "".join(self.output)[:60000]


def sanitize_resume_content(content: str) -> str:
    """Sanitize editor HTML. Plain text is escaped and retained as text."""
    content = (content or "")[:60000]
    if "<" not in content or ">" not in content:
        return escape(content)
    parser = _Sanitizer()
    parser.feed(content)
    parser.close()
    return parser.result()


class _BlockParser(HTMLParser):
    """Convert a safe resume HTML fragment into simple exportable blocks."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict] = []
        self.current: dict | None = None
        self.styles: list[dict] = [{}]
        self.list_stack: list[str] = []

    def _style_from_attrs(self, attrs):
        attrs = dict(attrs)
        result = dict(self.styles[-1])
        style = _safe_style(attrs.get("style", ""))
        for part in style.split(";"):
            if ":" in part:
                key, value = part.split(":", 1)
                result[key] = value
        if attrs.get("color") and _ALLOWED_COLORS.fullmatch(attrs["color"]):
            result["color"] = attrs["color"]
        if attrs.get("face") and _ALLOWED_FONT.fullmatch(attrs["face"]):
            result["font-family"] = attrs["face"]
        return result

    def _start_block(self, kind="p", align="left"):
        self._flush()
        self.current = {"type": kind, "align": align, "runs": []}

    def _flush(self):
        if self.current and self.current["runs"]:
            self.blocks.append(self.current)
        elif self.current and self.current.get("type") == "pagebreak":
            self.blocks.append(self.current)
        self.current = None

    def handle_starttag(self, tag, attrs):
        attrs_map = dict(attrs)
        style = self._style_from_attrs(attrs)
        if tag in {"p", "div", "h1", "h2", "h3", "li", "blockquote"}:
            kind = "li" if tag == "li" else "heading" if tag in {"h1", "h2", "h3"} else "p"
            align = style.get("text-align", "left")
            self._start_block(kind, align)
            if tag == "li":
                self.current["list"] = self.list_stack[-1] if self.list_stack else "ul"
        elif tag in {"ul", "ol"}:
            self.list_stack.append(tag)
        elif tag == "hr" and (attrs_map.get("class") == "page-break" or attrs_map.get("data-page-break") == "true"):
            self._flush()
            self.blocks.append({"type": "pagebreak", "runs": []})
        elif tag == "br":
            self._append("\n", style)
        elif tag in {"strong", "b", "em", "i", "u", "s", "a", "font", "span"}:
            if tag in {"strong", "b"}: style["bold"] = True
            if tag in {"em", "i"}: style["italic"] = True
            if tag == "u": style["underline"] = True
            if tag == "s": style["strike"] = True
            if tag == "a":
                href = attrs_map.get("href", "")
                if urlsplit(href).scheme.lower() in {"http", "https", "mailto", "tel"}:
                    style["href"] = href
            if tag == "font":
                size_map = {"1": "8pt", "2": "10pt", "3": "12pt", "4": "14pt", "5": "18pt", "6": "24pt", "7": "36pt"}
                if attrs_map.get("size") in size_map:
                    style["font-size"] = size_map[attrs_map["size"]]
            self.styles.append(style)

    def handle_endtag(self, tag):
        if tag in {"p", "div", "h1", "h2", "h3", "li", "blockquote"}:
            self._flush()
        elif tag in {"ul", "ol"} and self.list_stack:
            self.list_stack.pop()
        elif tag in {"strong", "b", "em", "i", "u", "s", "a", "font", "span"} and len(self.styles) > 1:
            self.styles.pop()

    def _append(self, text, style=None):
        if self.current is None:
            self.current = {"type": "p", "align": "left", "runs": []}
        style = dict(style or self.styles[-1])
        run = {"text": text, **{k: v for k, v in style.items() if k in {"bold", "italic", "underline", "strike", "color", "font-family", "font-size", "href"}}}
        runs = self.current["runs"]
        if runs and {k: v for k, v in runs[-1].items() if k != "text"} == {k: v for k, v in run.items() if k != "text"}:
            runs[-1]["text"] += text
        else:
            runs.append(run)

    def handle_data(self, data):
        self._append(data)

    def close(self):
        super().close()
        self._flush()


def resume_blocks(content: str) -> list[dict]:
    content = content or ""
    if "<" not in content or ">" not in content:
        return [{"type": "p", "align": "left", "runs": [{"text": line}]} for line in content.splitlines() if line.strip()]
    parser = _BlockParser()
    parser.feed(content)
    parser.close()
    return parser.blocks
