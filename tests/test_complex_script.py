import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from reportlab.lib.enums import TA_RIGHT

from markpress.core import MarkPressEngine
from markpress.themes import StyleConfig
from markpress.utils.utils import (
    contains_rtl,
    detect_script,
    font_has_char,
    needs_shaping,
    shape_mixed_text,
)


def _make_engine(config):
    tmp = tempfile.TemporaryDirectory()
    engine = MarkPressEngine(
        str(Path(tmp.name) / "out.pdf"),
        config=config,
        shared_katex=SimpleNamespace(close=lambda: None),
    )
    return tmp, engine


class ScriptDetectionTests(unittest.TestCase):
    def test_detects_scripts(self):
        self.assertEqual(detect_script("العربية"), "NotoSansArabic")
        self.assertEqual(detect_script("עברית"), "NotoSansHebrew")
        self.assertEqual(detect_script("हिन्दी"), "NotoSansDevanagari")
        self.assertEqual(detect_script("ภาษาไทย"), "NotoSansThai")
        self.assertIsNone(detect_script("中文 mixed English"))
        self.assertTrue(contains_rtl("العربية"))
        self.assertFalse(contains_rtl("中文"))

    def test_shape_mixed_keeps_cjk_and_wraps_rtl(self):
        shaped = shape_mixed_text("中文 العربية 单词")
        self.assertIn("中文", shaped)
        self.assertIn("单词", shaped)
        self.assertIn('<font face="NotoSansArabic">', shaped)


class GlyphFallbackTests(unittest.TestCase):
    def test_missing_glyph_routes_to_fallback_font(self):
        # Abkhaz 扩展西里尔字母：HarmonySC 缺失，NotoSans 有
        self.assertFalse(font_has_char("HarmonySC", "\u049f"))
        self.assertTrue(font_has_char("NotoSans", "\u049f"))
        self.assertTrue(needs_shaping("Аҟәа"))
        self.assertIn('face="NotoSans"', shape_mixed_text("Аҟәа"))

    def test_plain_latin_needs_no_shaping(self):
        self.assertFalse(needs_shaping("plain latin text"))
        self.assertFalse(needs_shaping("中文段落"))


class ScriptRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = StyleConfig.get_pre_build_style("academic")

    def _render(self, text):
        tmp, engine = _make_engine(self.config)
        try:
            return engine.text_renderer.render(text)[0]
        finally:
            tmp.cleanup()

    def test_arabic_paragraph_is_rtl(self):
        flow = self._render("هذه فقرة عربية")
        self.assertEqual(flow.style.alignment, TA_RIGHT)

    def test_mixed_paragraph_keeps_base_font_name(self):
        flow = self._render("中文 العربية 单词")
        self.assertNotEqual(flow.style.fontName, "NotoSansArabic")

    def test_complex_script_fonts_are_registered(self):
        from reportlab.pdfbase import pdfmetrics
        for name in (
            "NotoSansArabic",
            "NotoSansHebrew",
            "NotoSansDevanagari",
            "NotoSansThai",
            "NotoSansCherokee",
            "NotoSansCanadianAboriginal",
            "NotoSansTibetan",
            "NotoSansOldSouthArabian",
        ):
            self.assertIn(name, pdfmetrics.getRegisteredFontNames())

    def test_historic_scripts_detected(self):
        self.assertEqual(detect_script("𐩲𐩵𐩬"), "NotoSansOldSouthArabian")
        self.assertEqual(detect_script("ᏣᎳᎩ"), "NotoSansCherokee")
        self.assertEqual(detect_script("ᐃᓄᒃᑎᑐᑦ"), "NotoSansCanadianAboriginal")
        self.assertEqual(detect_script("ཀ"), "NotoSansTibetan")


if __name__ == "__main__":
    unittest.main()
