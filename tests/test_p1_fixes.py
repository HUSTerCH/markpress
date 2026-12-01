import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from reportlab.lib.units import mm

from markpress.core import MarkPressEngine
from markpress.renders.katex import PX_TO_PT
from markpress.themes import StyleConfig
from markpress.utils.utils import (
    APP_TMP,
    conversion_temp_dir,
    get_temp_dir,
    resolve_local_image_path,
)


class TempDirTests(unittest.TestCase):
    def test_conversion_temp_dir_isolated_and_removed(self):
        outer = get_temp_dir()
        self.assertEqual(outer, APP_TMP)

        with conversion_temp_dir() as tmp:
            self.assertNotEqual(tmp, outer)
            self.assertEqual(get_temp_dir(), tmp)
            probe = Path(tmp) / "tmp_probe.png"
            probe.write_bytes(b"x")

        self.assertFalse(Path(tmp).exists())
        self.assertEqual(get_temp_dir(), outer)


class ImagePathTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "assets").mkdir()
        self.image = self.root / "assets" / "fig 1.png"
        self.image.write_bytes(b"x")

    def tearDown(self):
        self._tmp.cleanup()

    def test_relative_path_inside_root(self):
        got = resolve_local_image_path("assets/fig 1.png", str(self.root), str(self.root))
        self.assertEqual(got, os.path.realpath(str(self.image)))

    def test_url_encoded_path_and_query_string(self):
        got = resolve_local_image_path("assets/fig%201.png?v=1#frag", str(self.root), str(self.root))
        self.assertEqual(got, os.path.realpath(str(self.image)))

    def test_absolute_path_outside_root_is_refused(self):
        outside = self.root.parent / "markpress_outside_probe.png"
        outside.write_bytes(b"x")
        try:
            self.assertIsNone(
                resolve_local_image_path(str(outside), str(self.root), str(self.root))
            )
        finally:
            outside.unlink()

    def test_missing_file_returns_none(self):
        self.assertIsNone(resolve_local_image_path("nope.png", str(self.root), str(self.root)))


class TableSplitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = StyleConfig.get_pre_build_style("academic")

    def _render_table(self, spans):
        with tempfile.TemporaryDirectory() as tmp:
            engine = MarkPressEngine(
                str(Path(tmp) / "table.pdf"),
                config=self.config,
                shared_katex=SimpleNamespace(close=lambda: None),
            )
            return engine.table_renderer.render(
                {
                    "header": ["A", "B"],
                    "body": [["1", "2"], ["3", "4"]],
                    "aligns": [None, None],
                    "spans": spans,
                },
                avail_width=160 * mm,
            )

    def test_split_in_row_enabled_without_spans(self):
        flowables = self._render_table([])
        table = next(f for f in flowables if hasattr(f, "splitInRow"))
        self.assertEqual(table.splitInRow, 1)

    def test_split_in_row_disabled_with_spans(self):
        flowables = self._render_table([((0, 0), (1, 0))])
        table = next(f for f in flowables if hasattr(f, "splitInRow"))
        self.assertEqual(table.splitInRow, 0)


class HtmlTableParserTests(unittest.TestCase):
    def test_header_colspan_and_no_duplicate_header_row(self):
        from bs4 import BeautifulSoup
        from markpress.converter import _parse_html_table

        soup = BeautifulSoup(
            '<table><thead><tr><th colspan="2">合并表头</th></tr></thead>'
            '<tr><td>a</td><td>b</td></tr></table>',
            'html.parser',
        )
        data = _parse_html_table(None, soup.find('table'))
        self.assertEqual(data["header"], ["合并表头", ""])
        self.assertEqual(data["body"], [["a", "b"]])
        self.assertIn(((0, 0), (1, 0)), data["spans"])

    def test_invalid_colspan_falls_back_to_one(self):
        from bs4 import BeautifulSoup
        from markpress.converter import _parse_html_table

        soup = BeautifulSoup(
            '<table><tr><td colspan="oops">x</td><td>y</td></tr></table>',
            'html.parser',
        )
        data = _parse_html_table(None, soup.find('table'))
        self.assertEqual(data["body"], [["x", "y"]])


class KatexScaleTests(unittest.TestCase):
    def test_px_to_pt_matches_css_conversion(self):
        self.assertAlmostEqual(PX_TO_PT, 0.75)


if __name__ == "__main__":
    unittest.main()
