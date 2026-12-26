"""Inline Markdown for the offline reader. Only source text enters the scanner."""
import re
from html import escape
from string import punctuation
from typing import NamedTuple, Optional
from urllib.parse import urlsplit

from ._mathml import latex_to_mathml


_CODE = re.compile(r"(?<!`)(``?)(?!`)([^\r\n]+?)(?<!`)\1(?!`)")
# Skip escaped delimiters, never skip past a malformed dollar closer to a later one.
_DOLLAR = re.compile(r"(?<!\$)\$(?![\s$])((?:\\[^\r\n]|[^\\$\r\n])+)(?<!\s)\$(?![\d$])")
_PARENS = re.compile(r"\\\(((?:\\[^()\r\n]|[^\\\r\n])+)\\\)")
_REFERENCE = re.compile(
    r"(?<![a-z0-9/])(?:(?P<doi>doi(?:[ \t]*[:：][ \t]*|[ \t]+))10\.\d{4,9}/"
    r"|https://(?:doi\.org/10\.\d{4,9}/|arxiv\.org/abs/|ui\.adsabs\.harvard\.edu/abs/))"
    r"[-a-z0-9_.+%/:()&=?#~]+", re.I | re.ASCII)
_MARKS = {"**": "strong", "__": "strong", "*": "em", "_": "em", "~~": "del"}


class _Span(NamedTuple):
    kind: str
    end: int
    value: str
    url: str = ""


def _literal(text: str, start: int) -> Optional[_Span]:
    char = text[start]
    if char == "`":
        m = _CODE.match(text, start)
        if m:
            body = m[2]
            if body.startswith(" ") and body.endswith(" ") and body.strip():
                body = body[1:-1]
            return _Span("code", m.end(), body)
    elif char == "$":
        m = _DOLLAR.match(text, start)
        if m:
            # A currency amount in prose can precede the opening $ of real math.
            if (m[1][0].isdigit() and _DOLLAR.match(text, m.end() - 1)
                    and re.search(r"[,;:!?，。；、：！？…\u3400-\u9fff]", m[1])):
                return None
            return _Span("math", m.end(), m[1])
    elif char == "\\":
        m = _PARENS.match(text, start)
        if m and m[1].strip():
            return _Span("math", m.end(), m[1])
    return None


def _balanced(text: str, start: int, closing: str) -> int:
    """Find the closing bracket or parenthesis, including nested pairs."""
    opening = text[start]
    i, depth = start + 1, 1
    while i < len(text) and text[i] not in "\r\n":
        char = text[i]
        if opening == "[" and char in "`$\\":
            span = _literal(text, i)
            if span:
                i = span.end
                continue
        if char == "\\":
            i += 1
        elif char == opening:
            depth += 1
            if depth > 32:
                return -1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _allowed(url: str) -> bool:
    if not url or re.search(r"""[\s\x00-\x1f\x7f<>"'\\]""", url):
        return False
    if url.startswith("#"):
        return True
    if not re.match(r"(?:https?|file)://", url, re.I | re.ASCII):
        return False
    try:
        parts = urlsplit(url)
        if parts.scheme == "file":
            return bool(parts.path)
        return bool(parts.hostname)
    except ValueError:
        return False


def _reference(text: str, start: int) -> Optional[_Span]:
    m = _REFERENCE.match(text, start)
    if not m:
        return None
    # Retain internal ADS dots and DOI parentheses but not surrounding Markdown.
    label = m[0]
    extra = label.count(")") - label.count("(")
    end = len(label)
    while end and (label[end - 1] in ".,:;!?~_" or (label[end - 1] == ")" and extra > 0)):
        if label[end - 1] == ")":
            extra -= 1
        end -= 1
    label = label[:end]
    url = "https://doi.org/" + label[len(m["doi"]):] if m["doi"] else label
    return _Span("reference", start + len(label), label, url)


def _link(text: str, start: int, kind: str) -> Optional[_Span]:
    label_end = _balanced(text, start, "]")
    if label_end > start and text.startswith("(", label_end + 1):
        end = _balanced(text, label_end + 1, ")")
        if end > 0:
            url = re.sub(r"\\([()])", r"\1", text[label_end + 2:end].strip())
            return _Span(kind, end + 1, text[start + 1:label_end], url)
    return None


def image_at(text: str, start: int) -> Optional[_Span]:
    if text.startswith("![", start):
        return _link(text, start + 1, "image")
    return None


def _span(text: str, start: int) -> Optional[_Span]:
    char = text[start]
    if char in "`$\\":
        return _literal(text, start)
    if char == "[":
        return _link(text, start, "link")
    if char == "!":
        return image_at(text, start)
    elif char in "hHdD":
        return _reference(text, start)
    return None


def protected_end(text: str, start: int) -> int:
    """Share exact source offsets with table and display-math block parsers."""
    if not 0 <= start < len(text) or text[start] not in "`$\\[!hHdD":
        return start
    if text[start] == "\\" and not text.startswith(r"\(", start):
        return start
    prev = start
    while prev and text[prev - 1] == "\\":
        prev -= 1
    if (start - prev) % 2:
        return start
    span = _span(text, start)
    return span.end if span else start


def _render_span(span: _Span, raw: str, links: bool) -> str:
    if span.kind == "code":
        return "<code>" + escape(span.value) + "</code>"
    if span.kind == "math":
        return latex_to_mathml(span.value, display=False)
    # Only the block renderer can emit a figure. Never turn a rejected image
    # into an ordinary link, including when it appears in another link label.
    if span.kind == "image" or not links or not _allowed(span.url):
        return escape(raw)
    # Labels allow inline formatting, never a second anchor. Destinations are opaque.
    body = _inline(span.value, links=False) if span.kind == "link" else escape(span.value)
    attrs = "" if span.url.startswith("#") else ' target="_blank" rel="noopener noreferrer"'
    return f'<a href="{escape(span.url)}"{attrs}>{body}</a>'


def _inline(text: str, links: bool) -> str:
    # Leave openers literal until matched. Store output indexes, never parse emitted HTML.
    parts = []
    pending = {mark: [] for mark in _MARKS}
    i = 0
    while i < len(text):
        token = _span(text, i)
        if token:
            parts.append(_render_span(token, text[i:token.end], links))
            i = token.end
            continue
        char = text[i]
        if char == "\\" and i + 1 < len(text) and text[i + 1] in punctuation:
            # Keep unmatched math delimiters visible for correction.
            if text[i + 1] in "()[]":
                parts.append("\\")
            parts.append(escape(text[i + 1]))
            i += 2
            continue
        if char in "*_" or text.startswith("~~", i):
            mark = char * 2 if text.startswith(char * 2, i) else char
            if char in "*_" and text.startswith(char * 3, i) and pending[char]:
                if not pending[mark] or pending[char][-1] > pending[mark][-1]:
                    mark = char
            end = i + len(mark)
            after = text[end:end + 1]
            before = text[i - 1:i] if i else ""
            # Permit CJK punctuation on both sides of emphasis. Keep *.fits,
            # *_P18_E1.json, and embedded wildcards in ASCII identifiers literal.
            close = before and not before.isspace()
            start = after and not after.isspace()
            if char == "_":
                # Scientific identifiers often combine Greek and ASCII letters.
                close = close and not after.isalnum()
                start = start and not before.isalnum() and after != "{"
                if before == "*" and (i < 2 or text[i - 2] != "*") and not pending["*"]:
                    start = False
            if char == "*":
                start = start and after != "/"
                if mark == "*":
                    start = start and after not in "._" and not (before.isascii() and before.isalnum())
            # A literal extension after a wildcard or dunder name, e.g. __init__.py.
            suffix = text[end + 1:end + 2]
            if mark in ("*", "_", "__") and after == "." and suffix.isascii() and suffix.isalnum():
                if close and pending[mark]:
                    pending[mark].pop()
                close = start = False
            if pending[mark] and close:
                index = pending[mark].pop()
                # Discard unmatched openers inside this pair to avoid crossed tags.
                for stack in pending.values():
                    while stack and stack[-1] > index:
                        stack.pop()
                parts[index] = "<" + _MARKS[mark] + ">"
                parts.append("</" + _MARKS[mark] + ">")
            else:
                if start:
                    pending[mark].append(len(parts))
                parts.append(mark)
            i = end
            continue
        parts.append("<br>" if char == "\n" else escape(char))
        i += 1
    return "".join(parts)


def inline(text: str) -> str:
    """Render plain source, including paragraph-internal line breaks."""
    return _inline(text.replace("\r\n", "\n").replace("\r", "\n"), links=True)
