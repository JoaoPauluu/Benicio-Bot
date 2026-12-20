"""Anki flashcards through AnkiConnect (one shared collection).

    anki baralhos                 list decks          anki baralho <n|nome>   pick your deck
    anki tags a, b, c             set your tags       anki atual              show deck + tags
    anki sync                     sync Anki           anki nova <frente>⏎<verso…>  new card

``anki nova`` answers with a rendered preview (TeX included). The author reacts to it:
👍 saves the card, 👎 discards it, 🤖 asks Gemini to proofread/format the back and sends a new preview.
Deck and tags are remembered per person; drafts live in memory and expire after an hour.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

from whatsapp_bot.core.context import Context
from whatsapp_bot.core.registry import command, on_reaction
from whatsapp_bot.core.roles import Role
from whatsapp_bot.services.anki import AnkiError, plain_to_anki_html
from whatsapp_bot.whatsapp.identity import sender_ids

log = logging.getLogger(__name__)

USAGE = "[baralhos | baralho <n|nome> | tags a, b | atual | sync | nova <frente>⏎<verso>]"
SAVE, DISCARD, FIX = "👍", "👎", "🤖"
LEGEND = f"Reaja nesta mensagem:\n{SAVE} salvar · {DISCARD} descartar · {FIX} corrigir com IA"
DRAFT_TTL = 3600  # seconds
PROMPT = "anki"   # prompts/anki.md

DECK_KEY, TAGS_KEY = "anki_deck", "anki_tags"
NEW = {"nova", "novo", "new", "add", "criar", "card", "cartao", "cartão"}
DECKS = {"baralhos", "decks"}
DECK = {"baralho", "deck"}
TAGS = {"tags", "tag"}
CURRENT = {"atual", "current", "config"}
SYNC = {"sync", "sincronizar"}
CLEAR = {"-", "limpar", "nenhuma", "none", "clear"}

HELP = (
    "📚 *Anki*\n"
    "• *anki baralhos* — lista os baralhos\n"
    "• *anki baralho <número|nome>* — escolhe seu baralho\n"
    "• *anki tags a, b, c* — define suas tags (*anki tags -* limpa)\n"
    "• *anki atual* — mostra baralho e tags\n"
    "• *anki sync* — sincroniza o Anki\n"
    "• *anki nova <frente>* e, nas linhas de baixo, o verso — cria um cartão\n\n"
    "Matemática em TeX: \\( … \\) na linha, \\[ … \\] em destaque."
)

_SKIN_TONES = re.compile("[\U0001f3fb-\U0001f3ff️]")


@dataclass
class Draft:
    chat: str
    author_ids: frozenset[str]
    front: str
    back: str
    deck: str
    tags: list[str]
    created: float = field(default_factory=time.time)


def normalize_emoji(emoji: str) -> str:
    """👍🏽 / ❤️ -> 👍 / ❤ (drop skin tones and the emoji variation selector)."""
    return _SKIN_TONES.sub("", emoji)


def parse_card(text: str) -> tuple[str, str]:
    """'Frente\\nverso 1\\nverso 2' -> ('Frente', 'verso 1\\nverso 2'). Front = first non-empty line."""
    lines = text.replace("\r\n", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        return "", ""
    return lines[0].strip(), "\n".join(lines[1:]).strip("\n").strip()


def parse_tags(text: str) -> list[str]:
    """'bio, prova 1,,cap 3' -> ['bio', 'prova_1', 'cap_3'] (Anki tags cannot contain spaces)."""
    tags = ("_".join(t.split()) for t in text.split(","))
    return list(dict.fromkeys(t for t in tags if t))


def _drafts(ctx: Context) -> dict[str, Draft]:
    drafts: dict[str, Draft] = ctx.bot.memory.setdefault("anki_drafts", {})
    now = time.time()
    for key in [k for k, d in drafts.items() if now - d.created > DRAFT_TTL]:
        del drafts[key]
    return drafts


def _ids(ctx: Context) -> set[str]:
    return sender_ids(ctx.incoming) if ctx.incoming else set()


def _deck(ctx: Context) -> str | None:
    return ctx.store.get_user_value(_ids(ctx), DECK_KEY)


def _tags(ctx: Context) -> list[str]:
    return list(ctx.store.get_user_value(_ids(ctx), TAGS_KEY, []))


def _show_tags(tags: list[str]) -> str:
    return ", ".join(tags) if tags else "(nenhuma)"


def caption(draft: Draft, note: str = "") -> str:
    head = f"{note}\n\n" if note else ""
    return (f"{head}📝 *Prévia do cartão*\nBaralho: {draft.deck} · Tags: {_show_tags(draft.tags)}\n\n"
            f"*Frente:* {draft.front}\n*Verso:*\n{draft.back}\n\n{LEGEND}")


async def send_preview(ctx: Context, draft: Draft, note: str = "") -> None:
    """Render front + back, send it with the reaction legend, and track the draft by the new message id."""
    msg_id = await ctx.send_tex(f"{draft.front}\n\n{draft.back}", caption(draft, note))
    if msg_id:
        draft.created = time.time()
        _drafts(ctx)[msg_id] = draft
    else:
        log.warning("anki preview sent without a message id; reactions to it will be ignored")


@command("anki", help="cria cartões no Anki (prévia com TeX; reaja 👍 👎 🤖)", usage=USAGE, role=Role.ANKI,
         aliases=("flashcard",))
async def anki(ctx: Context):
    sub = ctx.args[0].lower() if ctx.args else ""
    rest = ctx.rest.split(None, 1)[1] if len(ctx.rest.split(None, 1)) > 1 else ""

    try:
        if sub in NEW:
            await _new(ctx, rest)
        elif sub in DECKS or (sub in DECK and not rest.strip()):
            await _list_decks(ctx)
        elif sub in DECK:
            await _set_deck(ctx, rest.strip())
        elif sub in TAGS:
            await _set_tags(ctx, rest)
        elif sub in CURRENT:
            await ctx.reply(f"📚 Baralho: {_deck(ctx) or '(nenhum)'}\n🏷️ Tags: {_show_tags(_tags(ctx))}")
        elif sub in SYNC:
            await ctx.bot.anki.sync()
            await ctx.reply("🔄 Anki sincronizado.")
        else:
            await ctx.reply(HELP)
    except AnkiError as e:
        await ctx.reply(f"❌ Anki: {e}")


async def _list_decks(ctx: Context) -> None:
    decks = await ctx.bot.anki.deck_names()
    if not decks:
        await ctx.reply("Nenhum baralho no Anki.")
        return
    current = _deck(ctx)
    lines = ["📚 *Baralhos*"] + [f"{i}. {d}{' ✅' if d == current else ''}" for i, d in enumerate(decks, 1)]
    lines.append("\nEscolha com *anki baralho <número>*.")
    await ctx.reply("\n".join(lines))


def pick_deck(decks: list[str], choice: str) -> str | None:
    """By 1-based number, exact name, or a unique partial name (case-insensitive)."""
    if choice.isdigit():
        n = int(choice)
        return decks[n - 1] if 1 <= n <= len(decks) else None
    low = choice.lower()
    exact = [d for d in decks if d.lower() == low]
    if exact:
        return exact[0]
    partial = [d for d in decks if low in d.lower()]
    return partial[0] if len(partial) == 1 else None


async def _set_deck(ctx: Context, choice: str) -> None:
    deck = pick_deck(await ctx.bot.anki.deck_names(), choice)
    if deck is None:
        await ctx.reply(f"Não achei o baralho *{choice}*. Veja a lista com *anki baralhos*.")
        return
    ctx.store.set_user_value(_ids(ctx), DECK_KEY, deck)
    await ctx.reply(f"📚 Baralho definido: *{deck}*")


async def _set_tags(ctx: Context, text: str) -> None:
    tags = [] if text.strip().lower() in CLEAR else parse_tags(text)
    ctx.store.set_user_value(_ids(ctx), TAGS_KEY, tags)
    await ctx.reply(f"🏷️ Tags: {_show_tags(tags)}")


async def _new(ctx: Context, text: str) -> None:
    deck = _deck(ctx)
    if not deck:
        await ctx.reply("Escolha um baralho primeiro: *anki baralhos* e depois *anki baralho <número>*.")
        return
    front, back = parse_card(text)
    if not front or not back:
        await ctx.reply("Uso: *anki nova <frente>* e, nas linhas de baixo, o verso do cartão.")
        return
    draft = Draft(ctx.chat, frozenset(_ids(ctx)), front, back, deck, _tags(ctx))
    await send_preview(ctx, draft)


@on_reaction(role=Role.ANKI)
async def preview_reaction(ctx: Context):
    inc = ctx.incoming
    if inc is None:
        return
    drafts = _drafts(ctx)
    draft = drafts.get(inc.reaction_to)
    if draft is None or draft.chat != ctx.chat or not (_ids(ctx) & draft.author_ids):
        return
    emoji = normalize_emoji(inc.reaction)
    if emoji not in (SAVE, DISCARD, FIX):
        return
    ctx.handled = True
    del drafts[inc.reaction_to]  # taken while we work: a double tap can't save twice

    if emoji == DISCARD:
        await ctx.send("🗑️ Cartão descartado.")
    elif emoji == SAVE:
        await _save(ctx, draft, inc.reaction_to)
    else:
        await _fix(ctx, draft, inc.reaction_to)


async def _save(ctx: Context, draft: Draft, preview_id: str) -> None:
    s = ctx.settings
    try:
        note_id = await ctx.bot.anki.add_note(
            draft.deck, s.anki_model,
            {s.anki_front_field: plain_to_anki_html(draft.front), s.anki_back_field: plain_to_anki_html(draft.back)},
            draft.tags,
        )
    except AnkiError as e:
        _drafts(ctx)[preview_id] = draft
        await ctx.send(f"❌ Não salvei o cartão: {e}\nResolva e reaja {SAVE} de novo na prévia.")
        return
    await ctx.send(f"✅ Cartão salvo em *{draft.deck}* (nota {note_id}).")


async def _fix(ctx: Context, draft: Draft, preview_id: str) -> None:
    fixed = await ctx.ai.rewrite(draft.back, PROMPT)
    if not fixed:
        _drafts(ctx)[preview_id] = draft
        await ctx.send(f"{FIX} A IA não respondeu agora. A prévia anterior continua valendo.")
        return
    draft.back = fixed
    await send_preview(ctx, draft, f"{FIX} Verso corrigido pela IA.")
