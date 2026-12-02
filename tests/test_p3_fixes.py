import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bs4 import BeautifulSoup
from fastapi import HTTPException

from markpress.converter import _parse_html_table
from markpress.core import MarkPressEngine
from markpress.server import _read_limited
from markpress.themes import StyleConfig


def _parse_table(html: str):
    soup = BeautifulSoup(html, "html.parser")
    return _parse_html_table(None, soup.find("table"))


def _make_engine(config):
    tmp = tempfile.TemporaryDirectory()
    engine = MarkPressEngine(
        str(Path(tmp.name) / "out.pdf"),
        config=config,
        shared_katex=SimpleNamespace(close=lambda: None),
    )
    return tmp, engine


class RowspanRobustnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = StyleConfig.get_pre_build_style("academic")

    def test_tall_rowspan_emits_no_vertical_span(self):
        rows = "".join(f"<tr><td>{i}</td></tr>" for i in range(2, 21))
        html = f"<table><tr><td rowspan='20'>Category</td><td>1</td></tr>{rows}</table>"
        data = _parse_table(html)
        vertical = [
            (start, end) for start, end in data.get("spans", [])
            if start[1] != end[1]
        ]
        self.assertEqual(vertical, [])
        self.assertEqual(len(data["body"]), 20)
        self.assertEqual(data["body"][0], ["Category", "1"])
        self.assertEqual(data["body"][1], ["", "2"])

    def test_tall_rowspan_table_builds(self):
        rows = "".join(f"<tr><td>{i}</td></tr>" for i in range(2, 21))
        html = f"<table><tr><td rowspan='20'>Category</td><td>1</td></tr>{rows}</table>"
        data = _parse_table(html)
        tmp, engine = _make_engine(self.config)
        try:
            engine.add_table(data)
            engine.save_pdf()  # 不抛 LayoutError 即通过
        finally:
            tmp.cleanup()

    def test_multi_row_thead_keeps_extra_rows_and_alignment(self):
        html = (
            "<table><thead>"
            "<tr><th rowspan='2'>Category</th><th>Jan</th><th>Feb</th></tr>"
            "<tr><th colspan='2'>Months</th></tr>"
            "</thead><tbody>"
            "<tr><td>A</td><td>1</td><td>2</td></tr>"
            "<tr><td>B</td><td>3</td><td>4</td></tr>"
            "</tbody></table>"
        )
        data = _parse_table(html)
        self.assertEqual(data["header"], ["Category", "Jan", "Feb"])
        self.assertEqual(data["body"][0], ["Months", "", ""])
        self.assertEqual(data["body"][1], ["A", "1", "2"])
        self.assertEqual(data["body"][2], ["B", "3", "4"])
        vertical = [
            (start, end) for start, end in data.get("spans", [])
            if start[1] != end[1]
        ]
        self.assertEqual(vertical, [])


class PageBackgroundWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = StyleConfig.get_pre_build_style("academic")

    def test_save_pdf_passes_page_callbacks(self):
        tmp, engine = _make_engine(self.config)
        try:
            calls = {}
            engine.doc.build = lambda story, **kwargs: calls.update(kwargs)
            engine.save_pdf()
            self.assertEqual(calls.get("onFirstPage"), engine._paint_page_background)
            self.assertEqual(calls.get("onLaterPages"), engine._paint_page_background)
        finally:
            tmp.cleanup()


class LinkColorWhitelistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = StyleConfig.get_pre_build_style("academic")

    def test_text_sanitizer_keeps_anchor_color(self):
        tmp, engine = _make_engine(self.config)
        try:
            out = engine.text_renderer._sanitize_html_for_reportlab(
                '<a href="https://e" color="#0366D6">link</a>'
            )
            self.assertIn('color="#0366D6"', out)
        finally:
            tmp.cleanup()

    def test_heading_sanitizer_keeps_anchor_color(self):
        tmp, engine = _make_engine(self.config)
        try:
            out = engine.heading_renderer._sanitize_heading_xml(
                '<a href="https://e" color="#0366D6">link</a>'
            )
            self.assertIn('color="#0366D6"', out)
        finally:
            tmp.cleanup()


class UploadLimitTests(unittest.TestCase):
    class _Upload:
        def __init__(self, data: bytes, size=None):
            self.file = io.BytesIO(data)
            self.size = size

    def test_declared_size_over_limit_is_rejected(self):
        with self.assertRaises(HTTPException) as ctx:
            _read_limited(self._Upload(b"x" * 100, size=100), 50, "test")
        self.assertEqual(ctx.exception.status_code, 413)

    def test_actual_size_over_limit_is_rejected(self):
        with self.assertRaises(HTTPException) as ctx:
            _read_limited(self._Upload(b"x" * 100, size=None), 50, "test")
        self.assertEqual(ctx.exception.status_code, 413)

    def test_under_limit_returns_data(self):
        self.assertEqual(
            _read_limited(self._Upload(b"x" * 10, size=10), 50, "test"),
            b"x" * 10,
        )


if __name__ == "__main__":
    unittest.main()
