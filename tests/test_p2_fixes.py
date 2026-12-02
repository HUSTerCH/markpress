import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from reportlab.lib import pagesizes
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT

from markpress.core import MarkPressEngine
from markpress.themes import StyleConfig
from markpress.utils.utils import get_theme_path


def _stub_katex():
    return SimpleNamespace(close=lambda: None)


def _make_engine(config):
    tmp = tempfile.TemporaryDirectory()
    engine = MarkPressEngine(
        str(Path(tmp.name) / "out.pdf"), config=config, shared_katex=_stub_katex()
    )
    return tmp, engine


class _Recorder:
    def __init__(self):
        self.texts = []

    def add_text(self, text, align=None):
        self.texts.append(text)

    def add_heading(self, text, level, align=None):
        self.texts.append(text)

    def add_horizontal_rule(self):
        self.texts.append("__HR__")


class PageSizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = StyleConfig.get_pre_build_style("academic")

    def _size(self, size, orientation="portrait"):
        cfg = replace(self.base, page=replace(self.base.page, size=size, orientation=orientation))
        tmp, engine = _make_engine(cfg)
        try:
            return tuple(engine.doc.pagesize)
        finally:
            tmp.cleanup()

    def test_supported_sizes(self):
        for size, expected in [
            ("A4", pagesizes.A4),
            ("A3", pagesizes.A3),
            ("A5", pagesizes.A5),
            ("Letter", pagesizes.LETTER),
            ("Legal", pagesizes.LEGAL),
        ]:
            self.assertEqual(self._size(size), tuple(expected), size)

    def test_landscape_swaps_dimensions(self):
        w, h = self._size("A4", "landscape")
        self.assertEqual((w, h), (pagesizes.A4[1], pagesizes.A4[0]))


class ThemeOptionalFieldTests(unittest.TestCase):
    def test_missing_optional_fields_fall_back_to_defaults(self):
        with get_theme_path("academic.json") as p:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        del data["styles"]["code"]["highlight_colors"]
        del data["styles"]["code"]["style_name"]
        del data["styles"]["code"]["show_line_numbers"]
        del data["styles"]["quote"]["text_color"]

        cfg = StyleConfig.from_json_obj(data)
        self.assertEqual(dict(cfg.styles.code.highlight_colors), {})
        self.assertEqual(cfg.styles.code.style_name, "default")
        self.assertFalse(cfg.styles.code.show_line_numbers)
        self.assertEqual(cfg.styles.quote.text_color, "#666666")


class HeadingAlignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = StyleConfig.get_pre_build_style("academic")

    def _render(self, align):
        tmp, engine = _make_engine(self.base)
        try:
            return engine.heading_renderer.render("Title", 2, align=align)[0]
        finally:
            tmp.cleanup()

    def test_none_uses_theme_alignment(self):
        self.assertEqual(self._render(None).style.alignment, TA_LEFT)  # academic h2 = LEFT

    def test_explicit_center(self):
        self.assertEqual(self._render("center").style.alignment, TA_CENTER)

    def test_explicit_right(self):
        self.assertEqual(self._render("right").style.alignment, TA_RIGHT)


class InlinePluginTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = StyleConfig.get_pre_build_style("academic")

    def _engine(self):
        tmp, engine = _make_engine(self.base)
        self.addCleanup(tmp.cleanup)
        return engine

    def test_plugin_tokens_are_preserved(self):
        from markpress.converter import _render_inline

        engine = self._engine()
        tokens = [
            {"type": "strikethrough", "children": [{"type": "text", "raw": "del"}]},
            {"type": "mark", "children": [{"type": "text", "raw": "mark"}]},
            {"type": "insert", "children": [{"type": "text", "raw": "ins"}]},
            {"type": "superscript", "children": [{"type": "text", "raw": "2"}]},
            {"type": "subscript", "children": [{"type": "text", "raw": "2"}]},
            {"type": "ruby", "raw": "漢字", "attrs": {"rt": "かんじ"}},
            {"type": "footnote_ref", "attrs": {"index": 1}},
            {"type": "abbr", "children": [{"type": "text", "raw": "HTML"}], "attrs": {"title": "Hyper"}},
            {"type": "spoiler", "children": [{"type": "text", "raw": "secret"}]},
        ]
        out = _render_inline(engine, tokens, ".")
        for needle in [
            "<strike>del</strike>",
            'backColor="#FFF59D"',
            "<u>ins</u>",
            "<super>2</super>",
            "<sub>2</sub>",
            "漢字",
            "かんじ",
            "[1]",
            "HTML",
            "secret",
        ]:
            self.assertIn(needle, out)

    def test_link_uses_theme_link_color(self):
        from markpress.converter import _render_inline

        engine = self._engine()
        out = _render_inline(
            engine,
            [{"type": "link", "children": [{"type": "text", "raw": "x"}], "attrs": {"url": "https://e"}}],
            ".",
        )
        self.assertIn(f'color="{engine.config.colors.link}"', out)


class BlockPluginTests(unittest.TestCase):
    def test_task_list_items_keep_checkbox_state(self):
        from markpress.converter import _parse_list_items

        tokens = [
            {"type": "task_list_item", "attrs": {"checked": True},
             "children": [{"type": "block_text", "children": [{"type": "text", "raw": "done"}]}]},
            {"type": "task_list_item", "attrs": {"checked": False},
             "children": [{"type": "block_text", "children": [{"type": "text", "raw": "todo"}]}]},
        ]
        self.assertEqual(_parse_list_items(None, tokens), ["[x] done", "[ ] todo"])

    def test_def_list_and_footnotes_are_rendered(self):
        from markpress.converter import _render_ast

        rec = _Recorder()
        _render_ast(rec, [{
            "type": "def_list",
            "children": [
                {"type": "def_list_head", "children": [{"type": "text", "raw": "Term"}]},
                {"type": "def_list_item", "children": [
                    {"type": "block_text", "children": [{"type": "text", "raw": "Definition"}]}
                ]},
            ],
        }], ".")
        self.assertIn("<b>Term</b>", rec.texts)
        self.assertTrue(any("Definition" in t for t in rec.texts))

        rec2 = _Recorder()
        _render_ast(rec2, [{
            "type": "footnotes",
            "children": [{
                "type": "footnote_item",
                "attrs": {"key": "a", "index": 1},
                "children": [{"type": "paragraph", "children": [{"type": "text", "raw": "note text"}]}],
            }],
        }], ".")
        self.assertIn("__HR__", rec2.texts)
        self.assertTrue(any("[1]" in t and "note text" in t for t in rec2.texts))


class HtmlCommentTests(unittest.TestCase):
    def test_comments_and_placeholders_are_stripped(self):
        from markpress.converter import strip_html_comments

        self.assertEqual(strip_html_comments("a<!-- hidden -->b"), "ab")
        self.assertEqual(
            strip_html_comments('a<span class="markpress-comment"></span>b'), "ab"
        )


class ContentDispositionTests(unittest.TestCase):
    def test_non_ascii_filename_is_rfc5987_encoded(self):
        from markpress.server import _content_disposition

        header = _content_disposition("随机过程试卷.md")
        header.encode("latin-1")  # 必须能放进 HTTP 头
        self.assertIn("filename*=UTF-8''", header)
        self.assertIn("%E9%9A%8F", header)

    def test_quotes_and_backslashes_are_sanitized_in_fallback(self):
        from markpress.server import _content_disposition

        header = _content_disposition('a"b\\c.md')
        self.assertNotIn('filename="a"b', header)


class PageBackgroundTests(unittest.TestCase):
    class _Canvas:
        def __init__(self):
            self.calls = []

        def saveState(self):
            self.calls.append("save")

        def setFillColor(self, color):
            self.calls.append(("fill", color))

        def rect(self, *args, **kwargs):
            self.calls.append("rect")

        def restoreState(self):
            self.calls.append("restore")

    class _Doc:
        pagesize = (595.0, 842.0)

    def test_non_white_background_is_painted(self):
        base = StyleConfig.get_pre_build_style("academic")
        cfg = replace(base, page=replace(base.page, background_color="#EEEEEE"))
        tmp, engine = _make_engine(cfg)
        try:
            canvas = self._Canvas()
            engine._paint_page_background(canvas, self._Doc())
            self.assertIn("rect", canvas.calls)
        finally:
            tmp.cleanup()

    def test_white_background_is_skipped(self):
        base = StyleConfig.get_pre_build_style("academic")
        tmp, engine = _make_engine(base)
        try:
            canvas = self._Canvas()
            engine._paint_page_background(canvas, self._Doc())
            self.assertNotIn("rect", canvas.calls)
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
