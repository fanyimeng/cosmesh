"""Render a bounded, offline subset of LaTeX. No macro expansion or raw markup."""
from html import escape
import re
import unicodedata
from xml.etree import ElementTree as ET


_LETTERS = ("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu "
            "nu xi omicron pi rho sigma tau upsilon phi chi psi omega").split()
_GREEK = dict(zip(_LETTERS, "αβγδϵζηθικλμνξοπρστυϕχψω"))
_GREEK.update(zip((s.title() for s in _LETTERS), "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"))
_GREEK.update(varepsilon="ε", vartheta="ϑ", varphi="φ", varpi="ϖ", varrho="ϱ",
              varsigma="ς", varkappa="ϰ", ell="ℓ", hbar="ℏ", infty="∞")
_DELIMS = {
    "langle": "⟨", "rangle": "⟩", "lbrace": "{", "rbrace": "}", "{": "{", "}": "}",
    "lceil": "⌈", "rceil": "⌉", "lfloor": "⌊", "rfloor": "⌋", "backslash": "\\",
    "vert": "|", "lvert": "|", "rvert": "|", "Vert": "‖", "lVert": "‖", "rVert": "‖",
    "|": "‖", "lbrack": "[", "rbrack": "]", "uparrow": "↑", "downarrow": "↓",
}
_LITERAL = {c: c for c in "%$&#_{}"}
_SYMBOLS = {
    **_DELIMS, **_LITERAL,
    "approx": "≈", "sim": "∼", "simeq": "≃", "cong": "≅", "equiv": "≡",
    "neq": "≠", "ne": "≠", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥",
    "ll": "≪", "gg": "≫", "lesssim": "≲", "gtrsim": "≳", "propto": "∝",
    "pm": "±", "mp": "∓", "times": "×", "cdot": "·", "div": "÷", "bullet": "∙",
    "oplus": "⊕", "otimes": "⊗", "odot": "⊙", "perp": "⊥", "parallel": "∥",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "mapsto": "↦",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "cup": "∪", "cap": "∩",
    "supset": "⊃", "supseteq": "⊇", "emptyset": "∅", "setminus": "∖",
    "forall": "∀", "exists": "∃", "land": "∧", "lor": "∨", "neg": "¬", "mid": "∣",
    "dagger": "†", "ddagger": "‡", "top": "⊤", "bot": "⊥", "ast": "∗",
    "star": "⋆", "circ": "∘", "partial": "∂", "nabla": "∇", "prime": "′",
    "dots": "…", "ldots": "…", "cdots": "⋯", "vdots": "⋮", "ddots": "⋱",
    "sum": "∑", "prod": "∏", "coprod": "∐", "bigcup": "⋃", "bigcap": "⋂",
    "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮",
}
_FUNCTIONS = frozenset(("sin cos tan cot sec csc arcsin arccos arctan sinh cosh tanh coth "
                        "exp ln log lg max min sup inf arg det dim lim gcd ker Pr hom deg").split())
_LIMITS = frozenset("min max sup inf lim sum prod coprod bigcup bigcap".split())
_ACCENTS = {"hat": "^", "widehat": "^", "bar": "¯", "overline": "¯", "tilde": "~",
            "widetilde": "~", "vec": "→", "dot": "˙", "ddot": "¨", "overrightarrow": "→"}
_SPACES = {",": "0.167em", ":": "0.222em", ";": "0.278em", "!": "-0.167em",
           "quad": "1em", "qquad": "2em", " ": "0.25em", "thinspace": "0.167em",
           "enspace": "0.5em"}
_FONTS = {"mathrm": "normal", "mathbf": "bold", "mathit": "italic",
          "mathbb": "double-struck", "mathcal": "script", "mathsf": "sans-serif"}
_TOKEN = re.compile(r"\\(?:[A-Za-z]+|.)|\s+|.", re.DOTALL)
_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _leaf(tag, text, **attrs):
    node = ET.Element(tag, attrs)
    node.text = text
    return node


def _wrap(tag, *children, **attrs):
    node = ET.Element(tag, attrs)
    node.extend(children)
    return node


def _font(node, variant):
    # Keep words together without flattening nested scripts, fractions or accents.
    if node.tag == "mrow" and all(c.tag == "mi" and not c.attrib for c in node):
        node = _leaf("mi", "".join(c.text for c in node))
    for leaf in node.iter("mi"):
        if variant == "double-struck" and leaf.text.isascii() and leaf.text.isalpha():
            chars = []
            for letter in leaf.text:
                name = "DOUBLE-STRUCK " + unicodedata.name(letter).removeprefix("LATIN ").replace("LETTER ", "")
                try:
                    chars.append(unicodedata.lookup("MATHEMATICAL " + name))
                except KeyError:  # Earlier Unicode entries, e.g. ℝ and ℂ.
                    chars.append(unicodedata.lookup(name))
            leaf.text = "".join(chars)
            leaf.set("mathvariant", "normal")
        else:
            leaf.set("mathvariant", variant)
    return node


class _Parser:
    def __init__(self, source):
        self.tokens = _TOKEN.findall(source)
        self.pos = 0

    def peek(self):
        while self.pos < len(self.tokens) and self.tokens[self.pos].isspace():
            self.pos += 1
        return self.tokens[self.pos] if self.pos < len(self.tokens) else ""

    def take(self):
        token = self.peek()
        if not token:
            raise ValueError("missing token")
        self.pos += 1
        return token

    def sequence(self, depth=0, end=""):
        items = []
        while self.peek() != end:
            items.append(self.scripted(depth))
        if end:
            self.take()
        if not items:
            raise ValueError("empty expression")
        return items[0] if len(items) == 1 else _wrap("mrow", *items)

    def scripted(self, depth):
        command = self.peek()[1:]
        base = self.atom(depth, number=True)
        under = command in _LIMITS
        if self.peek() in (r"\limits", r"\nolimits"):
            if not under and command not in ("int", "iint", "iiint", "oint", "operatorname"):
                raise ValueError("unexpected limit modifier")
            under = self.take() == r"\limits"
        sub = sup = None
        while self.peek() in ("_", "^", "'"):
            op = self.take()
            if (op == "_" and sub is not None) or (op != "_" and sup is not None):
                raise ValueError("duplicate script")
            if op == "_":
                sub = self.atom(depth + 1)
            elif op == "'":
                count = 1
                while self.peek() == "'":
                    self.take()
                    count += 1
                sup = _leaf("mo", "′" * count)
            else:
                sup = self.atom(depth + 1)
        if sub is not None and sup is not None:
            return _wrap("munderover" if under else "msubsup", base, sub, sup)
        if sub is not None:
            return _wrap("munder" if under else "msub", base, sub)
        if sup is not None:
            return _wrap("mover" if under else "msup", base, sup)
        return base

    def text(self):
        if self.take() != "{":
            raise ValueError("expected text group")
        out = []
        # Read raw tokens here. Math-mode whitespace skipping loses word boundaries.
        while self.pos < len(self.tokens):
            token = self.tokens[self.pos]
            self.pos += 1
            if token == "}":
                if not out:
                    raise ValueError("empty text group")
                return "".join(out)
            if token == "{" or token == "$":
                raise ValueError("nested text markup")
            if token.startswith("\\"):
                name = token[1:]
                token = (_LITERAL.get(name) or _GREEK.get(name) or
                         {" ": " ", ",": "\u2009", "textbackslash": "\\"}.get(name))
                if not token:
                    raise ValueError("unsupported text command")
            out.append(token)
        raise ValueError("unclosed text group")

    def delimiter(self):
        token = self.take()
        if token == ".":
            return []
        if token.startswith("\\"):
            token = _DELIMS[token[1:]]
        elif token not in "()[]<>|‖/⟨⟩⌈⌉⌊⌋":
            raise ValueError("invalid delimiter")
        return [_leaf("mo", {"<": "⟨", ">": "⟩"}.get(token, token), stretchy="true")]

    def atom(self, depth, number=False):
        if depth > 48:
            raise ValueError("formula too deep")
        token = self.take()
        if token == "{":
            return self.sequence(depth + 1, "}")
        if token in ("}", "^", "_", "$", "#", "%", "\\"):
            raise ValueError("unexpected token")
        if token.startswith("\\"):
            return self.command(token[1:], depth + 1)
        if token.isdecimal():
            # A bare argument (as in \frac12 or x^2) consumes exactly one token.
            start = self.pos - 1
            if number:
                while self.pos < len(self.tokens) and self.tokens[self.pos].isdecimal():
                    self.pos += 1
                if (self.pos + 1 < len(self.tokens) and self.tokens[self.pos] == "."
                        and self.tokens[self.pos + 1].isdecimal()):
                    self.pos += 1
                    while self.pos < len(self.tokens) and self.tokens[self.pos].isdecimal():
                        self.pos += 1
            return _leaf("mn", "".join(self.tokens[start:self.pos]))
        if token.isalpha():
            return _leaf("mi", token)
        if token == "~":
            return ET.Element("mspace", width="0.333em")
        return _leaf("mo", "−" if token == "-" else token)

    def command(self, name, depth):
        if name in ("frac", "dfrac", "tfrac"):
            frac = _wrap("mfrac", self.atom(depth), self.atom(depth))
            if name == "frac":
                return frac
            return _wrap("mstyle", frac, displaystyle="true" if name == "dfrac" else "false")
        if name == "sqrt":
            if self.peek() == "[":
                self.take()
                index = self.sequence(depth, "]")
                return _wrap("mroot", self.atom(depth), index)
            return _wrap("msqrt", self.atom(depth))
        if name in _ACCENTS:
            return _wrap("mover", self.atom(depth), _leaf("mo", _ACCENTS[name]), accent="true")
        if name in _FONTS:
            return _font(self.atom(depth), _FONTS[name])
        if name in ("text", "textrm"):
            return _leaf("mtext", self.text())
        if name == "operatorname":
            return _leaf("mi", self.text(), mathvariant="normal")
        if name == "left":
            left = self.delimiter()
            body = self.sequence(depth, r"\right")
            return _wrap("mrow", *left, body, *self.delimiter())
        if name in _GREEK:
            attrs = {"mathvariant": "normal"} if name[0].isupper() else {}
            return _leaf("mi", _GREEK[name], **attrs)
        if name in _FUNCTIONS:
            return _leaf("mi", name, mathvariant="normal")
        if name in _SYMBOLS:
            return _leaf("mo", _SYMBOLS[name])
        if name in _SPACES:
            return ET.Element("mspace", width=_SPACES[name])
        raise ValueError("unsupported command")


def latex_to_mathml(latex: str, *, display: bool = False) -> str:
    """Compile one formula without its delimiters, or show the entire escaped source."""
    try:
        if len(latex) > 16384 or _BAD_XML.search(latex):
            raise ValueError("formula outside supported limits")
        root = _wrap("math", _Parser(latex).sequence(), xmlns="http://www.w3.org/1998/Math/MathML",
                     display="block" if display else "inline")
        xml = ET.tostring(root, encoding="unicode")
        ET.fromstring(xml)
        return xml
    except (ValueError, KeyError, RecursionError, OverflowError, ET.ParseError):
        safe = _BAD_XML.sub(lambda m: m[0].encode("unicode_escape").decode("ascii"), latex)
        return "<code>" + escape(safe) + "</code>"
