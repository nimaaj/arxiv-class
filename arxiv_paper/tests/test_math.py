from __future__ import annotations

from arxiv_paper.backends.math import KeepTexRenderer, StripRenderer, UnicodeRenderer


def test_keep_tex_preserves_math() -> None:
    r = KeepTexRenderer()
    fragment = r"The energy $E = mc^2$ is famous."
    assert r.render(fragment) == fragment


def test_keep_tex_preserves_display_math() -> None:
    r = KeepTexRenderer()
    fragment = r"$$\int_0^\infty e^{-x} dx = 1$$"
    assert r.render(fragment) == fragment


def test_strip_removes_inline_math() -> None:
    r = StripRenderer()
    result = r.render(r"Energy $E = mc^2$ is important.")
    assert "$" not in result
    assert "Energy" in result
    assert "important" in result


def test_strip_removes_display_math() -> None:
    r = StripRenderer()
    result = r.render(r"See equation $$E = mc^2$$ below.")
    assert "$$" not in result
    assert "See equation" in result


def test_unicode_does_not_raise_on_math() -> None:
    r = UnicodeRenderer()
    result = r.render(r"$\alpha + \beta = \gamma$")
    assert isinstance(result, str)
    assert len(result) > 0


def test_unicode_does_not_raise_on_plain_text() -> None:
    r = UnicodeRenderer()
    result = r.render("Plain text with no math.")
    assert "Plain text" in result


def test_unicode_does_not_raise_on_garbage() -> None:
    r = UnicodeRenderer()
    # Should not raise even on broken LaTeX
    result = r.render(r"$\invalid{broken")
    assert isinstance(result, str)
