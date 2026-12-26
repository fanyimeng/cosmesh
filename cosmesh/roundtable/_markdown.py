"""Small offline Markdown block renderer for Round Table messages.

Only emit elements we construct. Inline parsing always gets source text, never
the output of another renderer. Figures require an explicit local artifact root.
"""
import re
from html import escape

from ._artifacts import image_uri
from ._inline import image_at, inline, protected_end
from ._mathml import latex_to_mathml


_FENCE = re.compile(r"^ *(`{3,}|~{3,})(.*)$")
_TITLE = re.compile(r"^ *(#{1,6})[ \t]+(.+)$")
_RULE = re.compile(r"^ *(?:(?:- *){3,}|(?:\* *){3,}|(?:_ *){3,})$")
_ITEM = re.compile(r"^( *)(?:[-*+•]|([0-9]{1,9})\.)[ \t]+(.*)$")
_QUOTE = re.compile(r"^ *> ?(.*)$")
_DISPLAY = {"$$": "$$", r"\[": r"\]"}
_MAX_DEPTH = 32


def _code_block(lines, start, fence):
    marker, hint = fence.groups()
    closing = re.compile(r"^ *" + marker[0] + "{%d,}" % len(marker) + r"\s*$")
    pos = start + 1
    while pos < len(lines) and not closing.match(lines[pos]):
        pos += 1
    language = hint.strip().split()[:1]
    attr = ""
    if language and re.fullmatch(r"[a-zA-Z0-9_+#.-]+", language[0]):
        attr = f' class="language-{language[0]}"'
    body = escape("\n".join(lines[start + 1:pos]))
    return f"<pre><code{attr}>{body}</code></pre>", pos + 1


def _end_delimiter(text, token, start):
    """Locate a closing display delimiter, skipping escaped characters."""
    pos = start
    while pos < len(text):
        if text.startswith(token, pos):
            return pos
        pos += 2 if text[pos] == "\\" else 1
    return -1


def _paragraph(text, artifacts_dir, tight=False):
    """Split figures and display math out of paragraphs, even amid prose."""
    parts = []

    def prose(value):
        value = value.strip("\n")
        if value.strip():
            fragment = inline(value)
            parts.append(fragment if tight else f"<p>{fragment}</p>")

    if "![" not in text and not any(opener in text for opener in _DISPLAY):
        prose(text)
        return "".join(parts)

    start = pos = 0
    while pos < len(text):
        opener = text[pos:pos + 2]
        if opener == "![" and (image := image_at(text, pos)):
            uri = image_uri(artifacts_dir, image.url)
            if uri:
                prose(text[start:pos])
                caption = escape(image.value)
                parts.append(f'<figure class="md-fig"><img src="{uri}" alt="{caption}" '
                             f'loading="lazy"><figcaption>{caption}</figcaption></figure>')
                start = image.end
            pos = image.end
        elif opener in _DISPLAY:
            end = _end_delimiter(text, _DISPLAY[opener], pos + 2)
            if end < 0:
                prose(text[start:pos])
                parts.append("<code>" + escape(text[pos:]) + "</code>")
                start = len(text)
                break
            prose(text[start:pos])
            math = latex_to_mathml(text[pos + 2:end], display=True)
            parts.append(f'<div class="math-block">{math}</div>')
            start = pos = end + 2
        else:
            end = protected_end(text, pos)
            pos = end if end > pos else pos + (2 if text[pos] == "\\" else 1)
    prose(text[start:])
    return "\n".join(parts)


def _cells(line):
    """Ignore pipes in code, math and link tokens, as well as escaped pipes."""
    cells = []
    text = line.strip()
    start = pos = 0
    while pos < len(text):
        if text[pos] == "|":
            cells.append(text[start:pos].strip())
            pos += 1
            start = pos
        else:
            end = protected_end(text, pos)
            pos = end if end > pos else pos + (2 if text[pos] == "\\" else 1)
    if not cells:
        return []
    if start < len(text):
        cells.append(text[start:].strip())
    if text.startswith("|"):
        cells.pop(0)
    return cells


def _table_header(lines, pos):
    if pos + 1 >= len(lines) or "|" not in lines[pos] or "|" not in lines[pos + 1]:
        return None
    separators = _cells(lines[pos + 1])
    if not separators or not all(re.fullmatch(r":?-+:?", s) for s in separators):
        return None
    headings = _cells(lines[pos])
    if len(headings) != len(separators):
        return None
    return headings, separators


def _table(lines, pos, header, artifacts_dir):
    headings, separators = header
    attrs = []
    for s in separators:
        side = "center" if s.startswith(":") and s.endswith(":") else (
            "right" if s.endswith(":") else "left" if s.startswith(":") else "")
        attrs.append(f' style="text-align:{side}"' if side else "")

    def row(cells, tag):
        return "<tr>" + "".join(
            f"<{tag}{attr}>{_paragraph(cells[i], artifacts_dir, tight=True) if i < len(cells) else ''}</{tag}>"
            for i, attr in enumerate(attrs)
        ) + "</tr>"

    html = ['<div class="table-wrap"><table><thead>', row(headings, "th"), "</thead><tbody>"]
    pos += 2
    while pos < len(lines) and "|" in lines[pos] and not _starts_block(lines[pos]):
        cells = _cells(lines[pos])
        if not cells:
            break
        html.append(row(cells, "td"))
        pos += 1
    html.append("</tbody></table></div>")
    return "".join(html), pos


def _starts_block(line):
    return (_FENCE.match(line) or _TITLE.match(line) or _RULE.match(line) or
            _QUOTE.match(line) or _ITEM.match(line) or line.lstrip()[:2] in _DISPLAY)


def _list_block(lines, pos, first, depth, artifacts_dir):
    indent, number, _ = first.groups()
    tag = "ol" if number else "ul"
    attr = f' start="{int(number)}"' if number and int(number) != 1 else ""
    html = [f"<{tag}{attr}>"]
    while pos < len(lines):
        item = _ITEM.match(lines[pos])
        if (not item or item[1] != indent or bool(item[2]) != bool(number)
                or _RULE.match(lines[pos])):
            break
        content = [item[3]]
        pos += 1
        while pos < len(lines):
            line = lines[pos]
            if not line.strip():
                content.append("")
            else:
                spaces = len(line) - len(line.lstrip(" "))
                if spaces <= len(indent) and (not content[-1] or _starts_block(line)):
                    break
                content.append(line[min(spaces, item.start(3)):])
            pos += 1
        while content and not content[-1]:
            content.pop()
        html.append("<li>" + _blocks(content, depth + 1, artifacts_dir, tight="" not in content) + "</li>")
    html.append(f"</{tag}>")
    return "".join(html), pos


def _blocks(lines, depth, artifacts_dir, tight=False):
    if depth > _MAX_DEPTH:
        return "<pre><code>" + escape("\n".join(lines)) + "</code></pre>"

    chunks = []
    pos = 0
    while pos < len(lines):
        line = lines[pos]
        if not line.strip():
            pos += 1
            continue
        if fence := _FENCE.match(line):
            block, pos = _code_block(lines, pos, fence)
        elif title := _TITLE.match(line):
            level = 3 if len(title[1]) <= 3 else 4
            text = re.sub(r"[ \t]+#+\s*$", "", title[2])
            block = f"<h{level}>{inline(text)}</h{level}>"
            pos += 1
        elif _RULE.match(line):
            block = "<hr>"
            pos += 1
        elif _QUOTE.match(line):
            quoted = []
            while pos < len(lines) and (match := _QUOTE.match(lines[pos])):
                quoted.append(match[1])
                pos += 1
            block = "<blockquote>" + _blocks(quoted, depth + 1, artifacts_dir) + "</blockquote>"
        elif item := _ITEM.match(line):
            block, pos = _list_block(lines, pos, item, depth, artifacts_dir)
        elif header := _table_header(lines, pos):
            block, pos = _table(lines, pos, header, artifacts_dir)
        else:
            start = pos
            pos += 1
            opener = line.lstrip()[:2]
            if opener in _DISPLAY:
                closer = _DISPLAY[opener]
                if _end_delimiter(line.lstrip(), closer, 2) < 0:
                    while pos < len(lines) and lines[pos].strip() and not _FENCE.match(lines[pos]):
                        pos += 1
                        if _end_delimiter(lines[pos - 1], closer, 0) >= 0:
                            break
            else:
                while pos < len(lines) and lines[pos].strip() and not _starts_block(lines[pos]):
                    if _table_header(lines, pos):
                        break
                    pos += 1
            block = _paragraph("\n".join(lines[start:pos]), artifacts_dir, tight)
        chunks.append(block)
    return "\n".join(chunks)


def render_markdown(text: str, artifacts_dir=None) -> str:
    """Produce a fragment for a post, its summary or the host's conclusion."""
    return _blocks(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 0, artifacts_dir)
