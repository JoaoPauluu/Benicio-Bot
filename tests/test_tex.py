from whatsapp_bot.services.tex import Segment, has_math, render_png, set_renderer, split_math
from whatsapp_bot.services.tex.mathtext import MathtextRenderer


def kinds(text):
    return [(s.kind, s.body) for s in split_math(text)]


def test_split_all_delimiters():
    assert kinds(r"a \(x^2\) b \[\frac{1}{2}\] c $y$ d $$z$$") == [
        ("text", "a "), ("inline", "x^2"), ("text", " b "), ("display", r"\frac{1}{2}"),
        ("text", " c "), ("inline", "y"), ("text", " d "), ("display", "z"),
    ]


def test_prices_escapes_and_unbalanced_stay_text():
    assert kinds("custa $5 e $6") == [("text", "custa $5 e $6")]
    assert kinds(r"R\$ 10 e \$x\$") == [("text", "R$ 10 e $x$")]
    assert kinds(r"abre \( e não fecha") == [("text", r"abre \( e não fecha")]
    assert kinds("$a\nb$") == [("text", "$a\nb$")]
    assert not has_math("nada aqui") and has_math(r"\(x\)")


def test_layout_glues_punctuation_and_keeps_lines():
    r = MathtextRenderer()
    lines = r.layout(split_math("A derivada de \\(x^2\\) é \\(2x\\), ok.\n\\[\\int x\\]\n- item"))
    assert lines == [("A derivada de $x^2$ é $2x$, ok.", False), (r"$\int x$", True), ("- item", False)]


def test_layout_falls_back_to_source_for_bad_math():
    lines = MathtextRenderer().layout([Segment("text", "ruim: "), Segment("inline", r"\frac{a}{")])
    assert lines == [(r"ruim: \frac{a}{", False)]


async def test_render_png_produces_png():
    png = await render_png("Área: \\(\\pi r^2\\) e \\(\\frac{a}{\\)")
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert (await render_png("")).startswith(b"\x89PNG")


async def test_renderer_is_pluggable():
    class Fake:
        name = "fake"

        def render(self, text):
            return text.encode()

    set_renderer(Fake())
    try:
        assert await render_png("oi") == b"oi"
    finally:
        set_renderer(None)


def test_extract_tex():
    from whatsapp_bot.services.tex import extract_tex

    assert extract_tex("só texto ok 👍") == ("só texto ok 👍", None)
    assert extract_tex("olha ai amigo\n<tex>\n\\(x^2\\)\n</tex>") == ("olha ai amigo", "\\(x^2\\)")
    assert extract_tex("antes <TEX>a</TEX> depois") == ("antes  depois", "\\[a\\]")
    assert extract_tex("legenda\n<tex>\\[\\int x\\]") == ("legenda", "\\[\\int x\\]")   # unclosed
    assert extract_tex("vazio <tex> </tex>") == ("vazio", None)
    assert extract_tex("<tex>a</tex> e <tex>b</tex>") == ("e", "\\[b\\]")


def test_extract_tex_tolerates_model_slips():
    from whatsapp_bot.services.tex import extract_tex

    assert extract_tex("oi\n<tex>\\(x\\)\n</text>") == ("oi", "\\(x\\)")              # wrong closing tag
    assert extract_tex("oi <tex>15\\% = 30</tex>") == ("oi", "\\[15\\% = 30\\]")     # no delimiters
