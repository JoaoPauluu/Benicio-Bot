"""Render prose with TeX math to an image, for chats that cannot show LaTeX.

This package is engine-agnostic. Callers use:

    from whatsapp_bot.services.tex import render_png
    png = await render_png(r"Área: \\(\\pi r^2\\)")      # or ctx.send_tex(text, caption)

Math is recognised with the usual delimiters: ``\\( … \\)`` and ``$ … $`` inline,
``\\[ … \\]`` and ``$$ … $$`` on their own line. ``\\$`` is a literal dollar sign.
:func:`split_math` exposes the parsed segments so any engine can lay them out.

The default engine is :class:`~whatsapp_bot.services.tex.mathtext.MathtextRenderer`
(matplotlib, no LaTeX install needed). To plug another one (real LaTeX, KaTeX, …),
implement :class:`TexRenderer` and call :func:`set_renderer`.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Literal, Protocol

Kind = Literal["text", "inline", "display"]

# (opening, closing, kind), longest openings first so "$$" wins over "$".
_DELIMITERS: tuple[tuple[str, str, Kind], ...] = (
    ("\\[", "\\]", "display"),
    ("\\(", "\\)", "inline"),
    ("$$", "$$", "display"),
    ("$", "$", "inline"),
)


@dataclass(frozen=True)
class Segment:
    kind: Kind
    body: str


def _find_close(text: str, close: str, start: int) -> int:
    """Index of the first unescaped ``close`` at or after ``start`` (-1 if none)."""
    i = start
    while (i := text.find(close, i)) != -1:
        if close.startswith("$") and i > 0 and text[i - 1] == "\\":
            i += 1
            continue
        return i
    return -1


def split_math(text: str) -> list[Segment]:
    """Split ``text`` into prose and math segments. Unbalanced delimiters stay as prose."""
    out: list[Segment] = []
    buf: list[str] = []
    i = 0

    def flush() -> None:
        if buf:
            out.append(Segment("text", "".join(buf)))
            buf.clear()

    while i < len(text):
        if text.startswith("\\$", i):
            buf.append("$")
            i += 2
            continue
        for opening, close, kind in _DELIMITERS:
            if not text.startswith(opening, i):
                continue
            start = i + len(opening)
            end = _find_close(text, close, start)
            body = text[start:end] if end != -1 else ""
            if end == -1 or not body.strip():
                continue
            # A single "$" follows Pandoc's rule so prices are not math ("custa $5 e $6"):
            # same line, no space just inside the delimiters, no digit right after the closing one.
            if opening == "$" and ("\n" in body or body != body.strip() or text[end + 1:end + 2].isdigit()):
                continue
            flush()
            out.append(Segment(kind, body.strip()))
            i = end + len(close)
            break
        else:
            buf.append(text[i])
            i += 1
    flush()
    return out


# The closing tag is matched loosely: models sometimes write "</text>".
_TEX_BLOCK = re.compile(r"<tex>(.*?)(?:</tex\w*>|$)", re.DOTALL | re.IGNORECASE)
_TEX_TAG = re.compile(r"</?tex\w*>", re.IGNORECASE)


def extract_tex(reply: str) -> tuple[str, str | None]:
    """Split an AI reply into (text, tex): the last ``<tex>…</tex>`` block, if any, is pulled out.

    An unclosed ``<tex>`` runs to the end of the reply. Stray tags never reach the chat.
    """
    blocks = _TEX_BLOCK.findall(reply)
    text = _TEX_TAG.sub("", _TEX_BLOCK.sub("", reply))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    tex = blocks[-1].strip() if blocks else ""
    if tex and not has_math(tex):  # bare TeX with no delimiters: treat it all as one display formula
        tex = f"\\[{tex}\\]"
    return text, tex or None


def has_math(text: str) -> bool:
    return any(s.kind != "text" for s in split_math(text))


class TexRenderer(Protocol):
    """A rendering engine: prose with TeX math in, PNG bytes out. May block; it runs in a thread."""

    name: str

    def render(self, text: str) -> bytes: ...


_renderer: TexRenderer | None = None


def get_renderer() -> TexRenderer:
    global _renderer
    if _renderer is None:
        from whatsapp_bot.services.tex.mathtext import MathtextRenderer

        _renderer = MathtextRenderer()
    return _renderer


def set_renderer(renderer: TexRenderer | None) -> None:
    """Swap the default engine (None restores the built-in one on next use)."""
    global _renderer
    _renderer = renderer


async def render_png(text: str, renderer: TexRenderer | None = None) -> bytes:
    """Render ``text`` to PNG without blocking the event loop."""
    return await asyncio.to_thread((renderer or get_renderer()).render, text)
