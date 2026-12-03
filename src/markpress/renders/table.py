from typing import Any, List, Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, Paragraph, Spacer, Table, TableStyle

from .base import BaseRenderer
import emoji

from ..utils.utils import (
    needs_shaping,
    replace_to_local_twemoji,
    shape_mixed_text,
)


class TableRenderer(BaseRenderer):
    """Markdown 表格渲染器，将解析后的表格数据转为 ReportLab Table"""

    ALIGN_MAP = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT}
    # 超过该列数的表格通常来自畸形 HTML（例如一行 2027 个 td），按文本段落降级渲染
    MAX_TABLE_COLS = 50

    def __init__(self, config, stylesheet):
        super().__init__(config, stylesheet)
        self._init_styles()

    def _init_styles(self):
        if "Table_Header" not in self.styles:
            t_conf = self.config.styles.table
            self.styles.add(ParagraphStyle(
                name="Table_Header",
                fontName=self.config.fonts.bold,
                fontSize=self.config.styles.body.font_size,
                leading=self.config.styles.body.font_size * 1.4,
                textColor=colors.HexColor(t_conf.header_text),
                wordWrap='CJK',
                splitLongWords=True,
            ))
        if "Table_Cell" not in self.styles:
            self.styles.add(ParagraphStyle(
                name="Table_Cell",
                fontName=self.config.fonts.regular,
                fontSize=self.config.styles.body.font_size,
                leading=self.config.styles.body.font_size * 1.4,
                textColor=colors.HexColor(self.config.colors.text_primary),
                wordWrap='CJK',
                splitLongWords=True,
            ))

    def render(self, data: Any, **kwargs) -> List[Flowable]:
        """
        渲染表格
        :param data: dict with keys 'header', 'body', 'aligns'
            - header: List[str]  表头单元格 XML 文本
            - body: List[List[str]]  每行的单元格 XML 文本
            - aligns: List[Optional[str]]  每列的对齐方式 ('left'/'center'/'right'/None)
        :param kwargs: avail_width 可用宽度
        """
        header: List[str] = data.get("header", [])
        body: List[List[str]] = data.get("body", [])
        aligns: List[Optional[str]] = data.get("aligns", [])
        spans = data.get("spans", [])
        avail_width = kwargs.get("avail_width", 160 * mm)

        if not header and not body:
            return []

        # 列数取表头、数据行与 SPAN 终点的最大值，避免 SPAN 指向不存在的列
        num_cols = len(header)
        for row in body:
            num_cols = max(num_cols, len(row))
        for _, (col_end, _) in spans:
            num_cols = max(num_cols, col_end + 1)
        if num_cols == 0:
            return []

        if num_cols > self.MAX_TABLE_COLS:
            return self._render_as_text(header, body)

        # 畸形 HTML 可能把整章文本吞进少数单元格，形成“巨型表格 + 大量空网格”。
        # 这类表格按文本段落降级，既保留内容，也避免整页只有空表格线。
        all_rows = ([header] if header else []) + body
        total_cells = sum(len(r) for r in all_rows)
        if total_cells:
            max_cell = max((len(c) for r in all_rows for c in r), default=0)
            total_text = sum(len(c) for r in all_rows for c in r)
            empty_cells = sum(1 for r in all_rows for c in r if not c.strip())
            if max_cell > 4000 or (
                total_text > 20000 and total_cells > 50 and empty_cells / total_cells > 0.5
            ):
                return self._render_as_text(header, body)

        # 等宽分配列宽；padding 必须跟着列宽动态收缩，否则窄列会出现负 availWidth。
        col_width = avail_width / num_cols
        col_widths = [col_width] * num_cols
        left_padding, right_padding = self._horizontal_padding(col_width)
        top_padding, bottom_padding = self._vertical_padding(col_width)

        # 单元格内的复杂脚本 / 缺失字形（数学符号、阿拉伯文等）需要整形与字体切换
        def _shape_cell(text: str) -> str:
            if not text:
                return text
            # 先做 emoji -> 本地 twemoji 图片替换（表格路径此前漏了这一步）
            text = emoji.replace_emoji(text, replace=replace_to_local_twemoji)
            if needs_shaping(text):
                return shape_mixed_text(text)
            return text

        header = [_shape_cell(c) for c in header]
        body = [[_shape_cell(c) for c in row] for row in body]

        # 构建 Paragraph 矩阵
        table_data = []

        if header:
            header_row = []
            for i in range(num_cols):
                cell_text = header[i] if i < len(header) else ""
                style = self._cell_style("Table_Header", aligns, i)
                header_row.append(Paragraph(cell_text or "", style))
            table_data.append(header_row)

        for row in body:
            data_row = []
            for i in range(num_cols):
                cell_text = row[i] if i < len(row) else ""
                style = self._cell_style("Table_Cell", aligns, i)
                data_row.append(Paragraph(cell_text or "", style))
            table_data.append(data_row)

        if not table_data:
            return []

        # splitInRow 允许超高的行/单元格跨页拆分；rowspan 表格也已验证可拆分
        t = Table(
            table_data,
            colWidths=col_widths,
            repeatRows=1 if header else 0,
            splitByRow=1,
            splitInRow=1,
            longTableOptimize=1,
            hAlign='LEFT',
        )

        # 构建样式命令
        t_conf = self.config.styles.table
        header_bg = colors.HexColor(t_conf.header_bg)
        row_even = colors.HexColor(t_conf.row_bg_even)
        row_odd = colors.HexColor(t_conf.row_bg_odd)
        grid_color = colors.HexColor(t_conf.grid_color)

        style_cmds = [
            ('GRID', (0, 0), (-1, -1), 0.5, grid_color),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), left_padding),
            ('RIGHTPADDING', (0, 0), (-1, -1), right_padding),
            ('TOPPADDING', (0, 0), (-1, -1), top_padding),
            ('BOTTOMPADDING', (0, 0), (-1, -1), bottom_padding),
        ]

        # 表头背景
        if header:
            style_cmds.append(('BACKGROUND', (0, 0), (-1, 0), header_bg))

        # 数据行斑马纹（自定义行背景色优先）
        row_backgrounds = data.get("row_backgrounds", {})
        data_start = 1 if header else 0
        total_rows = len(table_data)
        for row_idx in range(data_start, total_rows):
            if row_idx in row_backgrounds:
                bg = colors.HexColor(row_backgrounds[row_idx])
            else:
                bg = row_even if (row_idx - data_start) % 2 == 0 else row_odd
            style_cmds.append(('BACKGROUND', (0, row_idx), (-1, row_idx), bg))

        # 处理单元格合并 (colspan / rowspan)，并夹紧到表格边界内
        for (col_start, row_start), (col_end, row_end) in spans:
            c0 = max(0, min(col_start, num_cols - 1))
            c1 = max(0, min(col_end, num_cols - 1))
            r0 = max(0, min(row_start, total_rows - 1))
            r1 = max(0, min(row_end, total_rows - 1))
            if c1 >= c0 and r1 >= r0:
                style_cmds.append(('SPAN', (c0, r0), (c1, r1)))

        t.setStyle(TableStyle(style_cmds))

        return [Spacer(1, 2 * mm), t, Spacer(1, 4 * mm)]

    def _render_as_text(self, header: List[str], body: List[List[str]]) -> List[Flowable]:
        """超宽/畸形表格降级：逐行拼接非空单元格，避免负列宽崩溃。"""
        header = [shape_mixed_text(c) if c and needs_shaping(c) else c for c in header]
        body = [[shape_mixed_text(c) if c and needs_shaping(c) else c for c in row] for row in body]
        flowables: List[Flowable] = [Spacer(1, 2 * mm)]
        if header:
            cells = [c for c in header if c and c.strip()]
            if cells:
                flowables.append(Paragraph(" | ".join(cells), self.styles["Table_Header"]))
        for row in body:
            cells = [c for c in row if c and c.strip()]
            if cells:
                flowables.append(Paragraph(" | ".join(cells), self.styles["Table_Cell"]))
        flowables.append(Spacer(1, 4 * mm))
        return flowables

    @staticmethod
    def _horizontal_padding(col_width: float) -> tuple[float, float]:
        """保证单元格内部始终留出正的可用宽度。"""
        safe_width = max(float(col_width or 0), 2.0)
        padding_each_side = min(6.0, max(0.5, (safe_width - 2.0) / 2.0))
        return padding_each_side, padding_each_side

    @staticmethod
    def _vertical_padding(col_width: float) -> tuple[float, float]:
        if col_width < 18:
            return 1.0, 1.0
        if col_width < 28:
            return 2.0, 2.0
        return 4.0, 4.0

    def _cell_style(self, base_name: str, aligns: List[Optional[str]], col_idx: int) -> ParagraphStyle:
        """根据列对齐方式返回适配的 ParagraphStyle（命中缓存或动态创建）"""
        align_str = aligns[col_idx] if col_idx < len(aligns) and aligns[col_idx] else "left"
        cache_name = f"{base_name}_{align_str}"

        if cache_name in self.styles:
            return self.styles[cache_name]

        base = self.styles[base_name]
        aligned = ParagraphStyle(
            name=cache_name,
            parent=base,
            alignment=self.ALIGN_MAP.get(align_str, TA_LEFT),
        )
        self.styles.add(aligned)
        return aligned
