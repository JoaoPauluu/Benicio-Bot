"""Commentator mode: every N messages in a group, the AI replies to the last one (earlier ones as context)."""

import random
from collections import defaultdict, deque

from whatsapp_bot.core.context import Context
from whatsapp_bot.core.registry import command, feature, listener
from whatsapp_bot.core.roles import Role
from whatsapp_bot.services.conversation import reply_context
from whatsapp_bot.services.fallback import send_ai_error
from whatsapp_bot.services.stickers import COMMENT_BOTH, COMMENT_STICKER_ONLY, contextual_sticker

FEATURE = feature("comentarista", help="comenta a conversa a cada N mensagens")

CONTEXT_LIMIT = 30  # lines kept as context (mentions don't count, so they could pile up)
_buffers: dict[str, deque[str]] = defaultdict(lambda: deque(maxlen=CONTEXT_LIMIT))
_counts: dict[str, int] = defaultdict(int)  # counted messages since the last comment


INTERVAL_KEY = "comentarista_interval"
MIN_INTERVAL, MAX_INTERVAL = 2, 100


def interval(ctx: Context) -> int:
    """Messages between comments in this group: set with ``comentarista N``, else COMENTARISTA_INTERVAL."""
    return int(ctx.store.get_value(ctx.chat, INTERVAL_KEY, ctx.settings.comentarista_interval))


@command("comentarista", help="liga/desliga o modo comentarista neste grupo (N = a cada N mensagens)",
         usage="[N]", role=Role.ADMIN, group_only=True, aliases=("commentator", "comentador"))
async def toggle(ctx: Context):
    if ctx.args:
        arg = ctx.args[0]
        if not arg.isdigit() or not MIN_INTERVAL <= int(arg) <= MAX_INTERVAL:
            await ctx.reply(f"Uso: comentarista [N], com N entre {MIN_INTERVAL} e {MAX_INTERVAL}.")
            return
        ctx.store.set_value(ctx.chat, INTERVAL_KEY, int(arg))
        on = True
    else:
        on = not ctx.store.get_flag(ctx.chat, FEATURE.name)
    ctx.store.set_flag(ctx.chat, FEATURE.name, on)
    _buffers.pop(ctx.chat, None)
    _counts.pop(ctx.chat, None)
    n = interval(ctx)
    await ctx.reply(f"🎙️ Comentarista {'ligado' if on else 'desligado'}" + (f" (a cada {n} mensagens)." if on else "."))


@listener()
async def count_messages(ctx: Context):
    inc = ctx.incoming
    if not ctx.is_group or inc is None or not inc.text:
        return
    if not ctx.store.get_flag(ctx.chat, FEATURE.name):
        return
    identity = ctx.bot.identity
    mentioned = bool(inc.mentioned & identity.bot_ids)
    if mentioned and ctx.bot.registry.match(ctx.text)[0] is not None:
        return  # commands aren't conversation
    buf = _buffers[ctx.chat]
    buf.append(f"{inc.sender_name}: {ctx.text}")  # mentions of the bot stripped
    if mentioned:
        return  # summons the bot (it answers on its own): context only, doesn't count
    _counts[ctx.chat] += 1
    if _counts[ctx.chat] < interval(ctx):
        return
    lines = list(buf)
    buf.clear()
    _counts[ctx.chat] = 0
    if identity.is_bot(inc.quoted_participant):
        return  # a reply to the bot: the normal AI reply already answers it
    ctx.bot.spawn(_comment(ctx, lines[:-1], lines[-1]))


async def _comment(ctx: Context, context: list[str], target: str) -> None:
    extra = [ctx.ai.read_prompt("comentarista"), *ctx.chat_instructions()]
    parts = ["Mensagens anteriores do grupo (só contexto):", *context, ""] if context else []
    parts += [*reply_context(ctx), "Mensagem para responder:", target]
    contents = "\n".join(parts)
    roll = random.random()
    sticker_only = COMMENT_BOTH <= roll < COMMENT_BOTH + COMMENT_STICKER_ONLY
    if sticker_only and await contextual_sticker(ctx, contents, *extra):
        return  # sticker instead of text; no gif found -> fall back to the text comment
    text = await ctx.ai.ask(contents, *extra)
    if text is None:
        await send_ai_error(ctx)
        return  # no contextual sticker either: it would hit the failing Gemini again
    await ctx.reply(text)  # quotes the message that completed the batch
    if roll < COMMENT_BOTH:
        await contextual_sticker(ctx, contents, *extra)
