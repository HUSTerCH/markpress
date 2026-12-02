import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from reportlab.lib.enums import TA_JUSTIFY, TA_LEFT

from markpress.core import MarkPressEngine
from markpress.themes import StyleConfig
from markpress.utils.utils import contains_cjk


def _make_engine(config):
    tmp = tempfile.TemporaryDirectory()
    engine = MarkPressEngine(
        str(Path(tmp.name) / "out.pdf"),
        config=config,
        shared_katex=SimpleNamespace(close=lambda: None),
    )
    return tmp, engine


class CjkDetectionTests(unittest.TestCase):
    def test_cjk_detection(self):
        self.assertTrue(contains_cjk("中文段落"))
        self.assertTrue(contains_cjk("日本語のテキスト"))
        self.assertTrue(contains_cjk("한국어"))
        self.assertFalse(contains_cjk("plain latin text"))
        self.assertFalse(contains_cjk("Català"))


class JustificationRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = StyleConfig.get_pre_build_style("academic")

    def _render(self, xml):
        tmp, engine = _make_engine(self.config)
        try:
            return engine.text_renderer.render(xml)[0]
        finally:
            tmp.cleanup()

    def test_pure_cjk_keeps_theme_justify(self):
        self.assertEqual(self._render("中文段落，保持两端对齐。").style.alignment, TA_JUSTIFY)

    def test_latin_text_is_left_aligned(self):
        self.assertEqual(self._render("plain latin text").style.alignment, TA_LEFT)

    def test_cjk_with_link_is_left_aligned(self):
        flow = self._render('中文 <a href="https://e">链接</a> 段落')
        self.assertEqual(flow.style.alignment, TA_LEFT)

    def test_cjk_with_image_is_left_aligned(self):
        image = Path(__file__).parent / "assets" / "fig1.png"
        flow = self._render(f'中文 <img src="{image}" width="10" height="10"/> 段落')
        self.assertEqual(flow.style.alignment, TA_LEFT)


if __name__ == "__main__":
    unittest.main()
