"""TeX engine built on matplotlib's mathtext: no LaTeX install, no browser.

It covers the common commands (``\\frac``, ``\\sqrt``, ``\\int``, ``\\sum``, ``^``, ``_``,
greek letters, …) but not every LaTeX package or macro, so treat the image as a close
preview of what MathJax (e.g. inside Anki) will show. A formula mathtext cannot parse is
drawn as its raw source instead of failing the whole image.
"""

from __future__ import annotations

import io
import re
import threading

import matplotlib
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.mathtext import MathTextParser

from whatsapp_bot.services.tex import Segment, split_math

WRAP_WIDTH = 60      # approximate characters per line
FONT_SIZE = 15
EMPTY = "(vazio)"

_STYLE = {"mathtext.fontset": "cm", "font.family": "serif"}  # Computer Modern, like real LaTeX
_lock = threading.Lock()  # rcParams and mathtext caches are global state


# Environments mathtext cannot draw, rewritten to one line: (left, right, cell separator, row separator).
_ENVIRONMENTS = {
    "matrix": ("", "", r",\ ", r";\ \ "),
    "smallmatrix": ("", "", r",\ ", r";\ \ "),
    "array": ("", "", r",\ ", r";\ \ "),
    "pmatrix": (r"\left(", r"\right)", r",\ ", r";\ \ "),
    "bmatrix": (r"\left[", r"\right]", r",\ ", r";\ \ "),
    "Bmatrix": (r"\left\{", r"\right\}", r",\ ", r";\ \ "),
    "vmatrix": (r"\left|", r"\right|", r",\ ", r";\ \ "),
    "Vmatrix": (r"\left\|", r"\right\|", r",\ ", r";\ \ "),
    "cases": (r"\left\{", r"\right.", r"\quad ", r";\ \ "),
}
_ALIGN = (r"", r"", r"", r";\quad ")   # align, aligned, gather, equation, …: "&" just goes away
# Innermost \begin{env}…\end{env} (an array's column spec "{cc}" is dropped).
_ENV = re.compile(r"\\begin\{(\w+)\*?\}(?:\{[^}]*\})?((?:(?!\\begin\{).)*?)\\end\{\1\*?\}", re.DOTALL)
_COMMANDS = {r"\implies": r"\Rightarrow", r"\impliedby": r"\Leftarrow", r"\iff": r"\Leftrightarrow"}


def _env_to_line(m: re.Match) -> str:
    left, right, cell, row = _ENVIRONMENTS.get(m.group(1), _ALIGN)
    rows = [r.strip() for r in re.split(r"\\\\(?:\[[^\]]*\])?", m.group(2))]
    rows = [cell.join(c.strip() for c in r.split("&")) for r in rows if r]
    body = row.join(rows)
    return f"{left} {body} {right}" if left else body


def _unboxed(body: str) -> str:
    """``\\boxed{x}`` -> ``x`` (mathtext has no boxes)."""
    while (i := body.find("\\boxed{")) != -1:
        depth, j = 0, i + len("\\boxed")
        for j in range(j, len(body)):
            depth += {"{": 1, "}": -1}.get(body[j], 0)
            if depth == 0:
                break
        body = body[:i] + body[i + len("\\boxed{"):j] + body[j + 1:]
    return body


def simplify(body: str) -> str:
    """Rewrite TeX mathtext cannot parse (matrices, cases, align, \\implies, \\boxed) into one-line math it can."""
    while (new := _ENV.sub(_env_to_line, body)) != body:
        body = new
    body = re.sub(r"\\\\(?:\[[^\]]*\])?", r";\\quad ", body).replace("&", "")   # stray line breaks / alignment
    for old, new in _COMMANDS.items():
        body = re.sub(re.escape(old) + r"(?![a-zA-Z])", lambda _m, n=new: n, body)
    return _unboxed(body)


def _escape(text: str) -> str:
    """Prose for matplotlib: a bare "$" would start math mode."""
    return text.replace("$", r"\$")


class MathtextRenderer:
    name = "mathtext"

    def __init__(self, wrap_width: int = WRAP_WIDTH, font_size: int = FONT_SIZE, dpi: int = 200):
        self.wrap_width = wrap_width
        self.font_size = font_size
        self.dpi = dpi
        self._parser = MathTextParser("path")

    # ---- layout ---------------------------------------------------------
    def _math(self, body: str) -> tuple[str, int]:
        """A math token and its approximate visible width; raw source when mathtext rejects it."""
        body = " ".join(simplify(body).split())
        token = f"${body}$"
        try:
            self._parser.parse(token)
        except Exception:
            return _escape(body), len(body)
        return token, max(1, int(len(body) * 0.6))

    def layout(self, segments: list[Segment]) -> list[tuple[str, bool]]:
        """Segments -> wrapped lines of matplotlib text, each flagged ``centered`` (display math)."""
        lines: list[tuple[str, bool]] = []
        tokens: list[tuple[str, int]] = []   # (token, width) for the line being built

        def flush(force: bool = False) -> None:
            if tokens or force:
                width, words = 0, []
                for tok, w in tokens:
                    if words and width + 1 + w > self.wrap_width:
                        lines.append((" ".join(words), False))
                        width, words = 0, []
                    words.append(tok)
                    width += w + (1 if width else 0)
                lines.append((" ".join(words), False))
                tokens.clear()

        def add(tok: str, width: int, glue: bool) -> None:
            """Append a token; ``glue`` sticks it to the previous one ("x^2" + "," -> "x^2,")."""
            if glue and tokens:
                prev, w = tokens[-1]
                tokens[-1] = (prev + tok, w + width)
            else:
                tokens.append((tok, width))

        glue = False          # previous piece ended without whitespace
        after_display = False
        for seg in segments:
            if seg.kind == "display":
                flush()
                lines.append((self._math(seg.body)[0], True))
                glue, after_display = False, True
            elif seg.kind == "inline":
                add(*self._math(seg.body), glue)
                glue, after_display = True, False
            else:
                for n, part in enumerate(seg.body.split("\n")):
                    if n:
                        if not (after_display and n == 1 and not tokens):  # newline right after display math
                            flush(force=True)
                        glue = False
                    words = part.split()
                    for k, w in enumerate(words):
                        add(_escape(w), len(w), glue and k == 0 and not part[0].isspace())
                    if words:
                        glue = not part[-1].isspace()
                    elif part:
                        glue = False
                after_display = False
        flush()
        # Drop leading/trailing blank lines, keep inner ones as paragraph gaps.
        while lines and not lines[0][0]:
            lines.pop(0)
        while lines and not lines[-1][0]:
            lines.pop()
        return lines or [(EMPTY, False)]

    # ---- drawing --------------------------------------------------------
    def render(self, text: str) -> bytes:
        lines = self.layout(split_math(text))
        with _lock, matplotlib.rc_context(_STYLE):
            width = 7.5                            # inches, probe canvas only (the image fits the content)
            line_h = self.font_size / 72 * 1.25    # inches, height of a plain text line
            gap = line_h * 0.35

            # Pass 1: measure each line, so tall math (\sum, \frac) gets the room it needs.
            probe = Figure(figsize=(width, 1))
            renderer = FigureCanvasAgg(probe).get_renderer()
            rows: list[tuple[str, bool, float]] = []   # (line, centered, top offset)
            content_w = 0.0
            y = 0.0
            for line, centered in lines:
                if not line:
                    y += line_h * 0.6
                    continue
                if centered:
                    y += gap
                box = probe.text(0, 0, line, fontsize=self.font_size).get_window_extent(renderer)
                height = max(box.height / probe.dpi, line_h)
                content_w = max(content_w, box.width / probe.dpi)
                rows.append((line, centered, y))
                y += height + (gap * 2 if centered else gap)

            # Pass 2: a figure that fits, lines placed top-down in inches; display math centred on the text.
            margin = 0.3
            total = max(y, line_h) + 2 * margin
            fig = Figure(figsize=(content_w + 2 * margin, total))
            FigureCanvasAgg(fig)
            for line, centered, top in rows:
                x = margin + content_w / 2 if centered else margin
                fig.text(x, total - margin - top, line, fontsize=self.font_size, va="top",
                         ha="center" if centered else "left", transform=fig.dpi_scale_trans)
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=self.dpi, facecolor="white")
        return buf.getvalue()
