import json

import httpx
import pytest
from conftest import OWNER, dm, group_msg, reaction

from whatsapp_bot.commands.anki import LEGEND, normalize_emoji, parse_card, parse_tags, pick_deck
from whatsapp_bot.core.roles import Role
from whatsapp_bot.services.anki import Anki, AnkiError, plain_to_anki_html
from whatsapp_bot.services.tex import set_renderer

FRIEND = "5511900000007"   # has the anki role but did not write the card
STRANGER = "5511900000009"


class FakeRenderer:
    name = "fake"

    def render(self, text):
        return b"PNG:" + text.encode()


@pytest.fixture(autouse=True)
def fake_renderer():
    set_renderer(FakeRenderer())
    yield
    set_renderer(None)


class FakeAnkiConnect:
    """httpx transport that answers like AnkiConnect and records every request."""

    def __init__(self):
        self.requests = []
        self.decks = ["Bio", "Cálculo::Integrais"]
        self.error = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.error:
            return httpx.Response(200, json={"result": None, "error": self.error})
        result = {"deckNames": self.decks, "addNote": 1234, "sync": None, "version": 6}[body["action"]]
        return httpx.Response(200, json={"result": result, "error": None})

    def actions(self, name):
        return [r for r in self.requests if r["action"] == name]


@pytest.fixture
def anki(bot):
    server = FakeAnkiConnect()
    bot.anki = Anki("http://anki.test:8765", transport=httpx.MockTransport(server))
    return server


def texts(bot):
    return [s[1] for s in bot.client.sent]


async def make_card(bot, text="anki nova Integral\nA integral de \\(x\\)\n- passo 1\n- passo 2"):
    await bot.handle(dm("anki baralho 2"))
    await bot.handle(dm("anki tags cálculo, prova 1"))
    await bot.handle(dm(text))
    return bot.client.sent_ids[-1]


# ---- pure helpers ----------------------------------------------------------

def test_helpers():
    assert parse_card("Frente\nlinha 1\n\nlinha 2\n") == ("Frente", "linha 1\n\nlinha 2")
    assert parse_card("\n\nFrente\nverso") == ("Frente", "verso")
    assert parse_tags("bio, prova 1,,bio") == ["bio", "prova_1"]
    assert normalize_emoji("👍🏽") == "👍" and normalize_emoji("❤️") == "❤"
    decks = ["Bio", "Cálculo::Integrais", "Cálculo::Limites"]
    assert pick_deck(decks, "2") == "Cálculo::Integrais"
    assert pick_deck(decks, "bio") == "Bio"
    assert pick_deck(decks, "limit") == "Cálculo::Limites"
    assert pick_deck(decks, "cálculo") is None and pick_deck(decks, "9") is None


def test_plain_to_anki_html():
    assert plain_to_anki_html("Intro\n- a\n- b <c>\n\n1. um\n2) dois") == (
        "Intro<ul><li>a</li><li>b &lt;c&gt;</li></ul><br><br><ol><li>um</li><li>dois</li></ol>"
    )
    assert plain_to_anki_html("\\(x^2\\)\nfim") == "\\(x^2\\)<br>fim"


async def test_client_envelope_and_errors(anki):
    client = Anki("http://anki.test:8765", transport=httpx.MockTransport(anki))
    assert await client.deck_names() == ["Bio", "Cálculo::Integrais"]
    assert anki.requests[-1] == {"action": "deckNames", "version": 6}
    anki.error = "deck was not found"
    with pytest.raises(AnkiError, match="deck was not found"):
        await client.add_note("X", "Basic", {"Front": "a", "Back": "b"})

    def refuse(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(AnkiError, match="Anki está aberto"):
        await Anki("http://anki.test:8765", transport=httpx.MockTransport(refuse)).sync()


# ---- flow through the router ----------------------------------------------

async def test_list_and_pick_deck(bot, anki):
    await bot.handle(dm("anki baralhos"))
    assert "1. Bio" in texts(bot)[-1] and "2. Cálculo::Integrais" in texts(bot)[-1]
    await bot.handle(dm("anki baralho 2"))
    await bot.handle(dm("anki atual"))
    assert "Cálculo::Integrais" in texts(bot)[-1]
    await bot.handle(dm("anki baralho nada"))
    assert "Não achei" in texts(bot)[-1]


async def test_new_card_needs_a_deck(bot, anki):
    await bot.handle(dm("anki nova Frente\nVerso"))
    assert "Escolha um baralho" in texts(bot)[-1]


async def test_preview_then_thumbs_up_saves_card(bot, anki):
    preview = await make_card(bot)
    kind, caption, _ = bot.client.sent[-1]
    assert kind == "image" and LEGEND in caption
    assert "*Frente:* Integral" in caption and "- passo 1\n- passo 2" in caption  # line breaks survived

    await bot.handle(reaction("👍🏽", preview))
    note = anki.actions("addNote")[-1]["params"]["note"]
    assert note["deckName"] == "Cálculo::Integrais" and note["tags"] == ["cálculo", "prova_1"]
    assert note["fields"] == {"Front": "Integral",
                              "Back": "A integral de \\(x\\)<ul><li>passo 1</li><li>passo 2</li></ul>"}
    assert "✅" in texts(bot)[-1]

    await bot.handle(reaction("👍", preview))  # already saved: nothing happens
    assert len(anki.actions("addNote")) == 1


async def test_robot_rewrites_and_sends_new_preview(bot, anki):
    preview = await make_card(bot)
    await bot.handle(reaction("🤖", preview))
    new_preview = bot.client.sent_ids[-1]
    assert new_preview != preview
    assert bot.ai.calls[-1] == ("A integral de \\(x\\)\n- passo 1\n- passo 2", ("anki",))
    assert "Verso corrigido" in texts(bot)[-1] and "FIXED" in texts(bot)[-1] and LEGEND in texts(bot)[-1]

    await bot.handle(reaction("👍", preview))      # the old preview no longer counts
    assert anki.actions("addNote") == []
    await bot.handle(reaction("👍", new_preview))
    assert anki.actions("addNote")[-1]["params"]["note"]["fields"]["Back"] == "FIXED"


async def test_robot_failure_keeps_preview(bot, anki):
    preview = await make_card(bot)
    bot.ai.rewrite_answer = None
    await bot.handle(reaction("🤖", preview))
    assert "continua valendo" in texts(bot)[-1]
    await bot.handle(reaction("👍", preview))
    assert len(anki.actions("addNote")) == 1


async def test_thumbs_down_discards(bot, anki):
    preview = await make_card(bot)
    await bot.handle(reaction("👎", preview))
    assert "descartado" in texts(bot)[-1]
    await bot.handle(reaction("👍", preview))
    assert anki.actions("addNote") == []


async def test_save_error_keeps_draft_for_retry(bot, anki):
    preview = await make_card(bot)
    anki.error = "deck was not found"
    await bot.handle(reaction("👍", preview))
    assert "deck was not found" in texts(bot)[-1]
    anki.error = None
    await bot.handle(reaction("👍", preview))
    assert "✅" in texts(bot)[-1]


async def test_only_the_author_can_react(bot, anki):
    bot.store.grant_role({FRIEND}, Role.ANKI.value)
    preview = await make_card(bot)
    sent = len(bot.client.sent)
    await bot.handle(reaction("👍", preview, sender=FRIEND, chat=f"{OWNER}@s.whatsapp.net"))
    await bot.handle(reaction("😂", preview))   # other emojis are ignored
    assert len(bot.client.sent) == sent and anki.actions("addNote") == []


async def test_roles(bot, anki):
    await bot.handle(group_msg("anki atual", sender=STRANGER))
    assert "🚫" in texts(bot)[-1] and "anki" in texts(bot)[-1]
    bot.store.grant_role({STRANGER}, Role.ADMIN.value)   # admin holds every role but owner
    await bot.handle(group_msg("anki atual", sender=STRANGER))
    assert "Baralho" in texts(bot)[-1]
    bot.store.grant_role({FRIEND}, Role.ANKI.value)
    await bot.handle(group_msg("anki atual", sender=FRIEND))
    assert "Baralho" in texts(bot)[-1]


async def test_card_from_group_keeps_line_breaks(bot, anki):
    await bot.handle(dm("anki baralho 1"))
    await bot.handle(group_msg("anki nova Frente\nverso 1\nverso 2"))
    assert "*Frente:* Frente\n*Verso:*\nverso 1\nverso 2" in texts(bot)[-1]
