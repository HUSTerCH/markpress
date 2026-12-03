import copy
import io
import os
import sys
import tempfile

from reportlab.lib import colors, pagesizes
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, PageBreak, Spacer, Table, TableStyle
from reportlab.platypus.flowables import HRFlowable, Image

from .renders.image import ImageRenderer
from .renders.formular import FormulaRenderer
from .renders.katex import KatexRenderer
from .renders.list import ListRenderer
from .renders.code import CodeRenderer
from .renders.heading import HeadingRenderer
from .renders.table import TableRenderer
from .renders.text import TextRenderer
from .themes import StyleConfig
from .utils.fonts_manager import resolve_and_register_font
from .utils.utils import get_font_path, clear_temp_files, local_path_to_uri, SCRIPT_FONT_MAP, FALLBACK_FONT, APP_TMP


class _NullKatexRenderer:
    """KaTeX/Playwright 不可用时的降级实现：数学回退 matplotlib，SVG 回退文本占位。"""

    def render_image(self, latex: str, is_block: bool = False):
        return None, 0, 0

    def render_svg_url_to_png(self, url: str):
        return None, 0, 0

    def render_svg_url_to_file(self, url: str):
        return None, 0, 0

    def close(self):
        pass


class MarkPressEngine:
    def __init__(self, filename: str, theme_name: str = "academic", config: StyleConfig = None, shared_katex=None):
        # 创建临时文件夹

        os.makedirs(APP_TMP, exist_ok=True)
        # 保存的文件名
        self.filename = filename

        # 若外部传入已构建的 config，则直接使用，否则按 theme_name 加载预置主题
        self.config = config if config is not None else StyleConfig.get_pre_build_style(theme_name)

        # 自动保存开关，调试时可以启用
        self.auto_save_mode = False
        # 加载字体
        self._register_fonts()
        # 加载样式sheet
        self.stylesheet = getSampleStyleSheet()

        # Renderers，从上到下依次是 正文、标题、代码块、图片、公式和公式渲染器、列表
        self.text_renderer = TextRenderer(self.config, self.stylesheet)
        self.heading_renderer = HeadingRenderer(self.config, self.stylesheet)
        self.code_renderer = CodeRenderer(self.config, self.stylesheet)
        self.image_renderer = ImageRenderer(self.config, self.stylesheet)
        self.formula_renderer = FormulaRenderer(self.config, self.stylesheet)
        # self.katex_renderer = KatexRenderer(self.config, self.stylesheet)
        self.list_renderer = ListRenderer(self.config, self.stylesheet)
        self.table_renderer = TableRenderer(self.config, self.stylesheet)

        # 【防抖改造】：如果有现成的，直接接管；如果没有，再走昂贵的初始化逻辑
        if shared_katex is not None:
            self.katex_renderer = shared_katex
        else:
            try:
                self.katex_renderer = KatexRenderer(self.config, self.stylesheet)
            except Exception as e:
                # KaTeX/Playwright 不可用时降级，避免整个转换直接失败
                print(f"[MarkPress] KaTeX 引擎不可用，数学公式将回退到 matplotlib：{e}")
                self.katex_renderer = _NullKatexRenderer()

        # self.story 是最终输出列表
        # self.context_stack 用于存储嵌套层级的 (list_obj, available_width)
        self.story = []
        self.context_stack = []
        self.current_story = self.story  # 指针，指向当前正在写入的列表

        # 计算初始可用宽度
        self._init_doc_template()  # 这里会计算 self.page_width 等
        self.avail_width = self.doc.width  # 初始宽度 = 页面有效宽度

    def get_media_max_height(self, reserve_height: float = 0) -> float:
        """返回当前页面里单个不可拆分媒体元素允许占用的最大高度。"""
        safety_margin = 2 * mm
        max_height = float(self.doc.height) - float(reserve_height or 0) - safety_margin
        return max(max_height, 24 * mm)

    def fit_media_size(
        self,
        width: float,
        height: float,
        max_width: float = None,
        max_height: float = None,
    ) -> tuple[float, float]:
        """按比例缩放媒体尺寸，保证不会超过页面或调用方给出的上限。"""
        width = float(width or 0)
        height = float(height or 0)
        if width <= 0 or height <= 0:
            return 0.0, 0.0

        max_width = float(max_width if max_width is not None else self.avail_width)
        max_height = float(max_height if max_height is not None else self.get_media_max_height())

        scale = 1.0
        if max_width > 0:
            scale = min(scale, max_width / width)
        if max_height > 0:
            scale = min(scale, max_height / height)
        scale = min(scale, 1.0)

        return width * scale, height * scale

    def get_inline_media_limits(self) -> tuple[float, float]:
        """行内媒体必须足够保守，否则会把整段 Paragraph 撑爆。"""
        body_conf = self.config.styles.body
        max_height = max(body_conf.leading * 2.2, body_conf.font_size * 3.0)
        max_height = min(max_height, self.get_media_max_height() * 0.25)
        max_width = min(self.avail_width * 0.45, 50 * mm)
        return max_width, max_height

    def _register_fonts(self):
        """从 Config 读取字体名，并加载"""
        try:
            reg_base = self.config.fonts.regular
            bold_base = self.config.fonts.bold
            code_base = self.config.fonts.code

            # 构建待加载的资产矩阵：(逻辑名称, 物理文件名, 默认字体类型)
            fonts_to_load = [
                # 正文系列
                (reg_base, f"{reg_base}.ttf", "sans"),
                (bold_base, f"{bold_base}.ttf", "sans"),
                (f"{reg_base}-Italic", f"{reg_base}-Italic.ttf", "sans"),
                (f"{bold_base}-Italic", f"{bold_base}-Italic.ttf", "sans"),
                # 代码系列 (默认使用 mono 等宽寄生)
                (code_base, f"{code_base}.ttf", "mono"),
                (f"{code_base}-Bold", f"{code_base}-Bold.ttf", "mono"),
                (f"{code_base}-Italic", f"{code_base}-Italic.ttf", "mono"),
                (f"{code_base}-Bold-Italic", f"{code_base}-Bold-Italic.ttf", "mono")
            ]

            # 主题可以配置独立标题字体；未注册时 HeadingRenderer 会在 build 阶段报错
            heading_base = self.config.fonts.heading
            if heading_base not in (reg_base, bold_base):
                fonts_to_load.append((heading_base, f"{heading_base}.ttf", "sans"))

            for logical_name, filename, font_type in fonts_to_load:
                # 动态属性嗅探：如果用户配置了衬线体 (Serif)，强制修正兜底类型
                # 保证即使断网降级，学术论文依然能用系统的宋体渲染
                if "Serif" in logical_name:
                    font_type = "serif"

                # 交给三级防线全权处理
                resolve_and_register_font(logical_name, filename, font_type)

            # 资产就绪，向 ReportLab 注册字体族群关联
            pdfmetrics.registerFontFamily(
                self.config.fonts.regular,
                normal=self.config.fonts.regular,
                bold=self.config.fonts.bold,
                italic=f"{self.config.fonts.regular}-Italic",
                boldItalic=f"{self.config.fonts.bold}-Italic",
            )

            pdfmetrics.registerFontFamily(
                self.config.fonts.code,
                normal=self.config.fonts.code,
                bold=f"{self.config.fonts.code}-Bold",
                italic=f"{self.config.fonts.code}-Italic",
                boldItalic=f"{self.config.fonts.code}-Bold-Italic",
            )

            if heading_base not in (reg_base, bold_base):
                pdfmetrics.registerFontFamily(
                    heading_base,
                    normal=heading_base,
                    bold=heading_base,
                    italic=heading_base,
                    boldItalic=heading_base,
                )

            # 复杂脚本（阿拉伯/希伯来/天城文/泰文等）使用随包附带的 Noto 字体
            self._register_complex_scripts()

        except Exception as e:
            print(f"CRITICAL: Font pipeline completely failed - {e}", file=sys.stderr)
            # 字体管线崩溃不可饶恕，必须立刻抛出异常打断进程
            raise e
        # try:
        #     fonts_to_load = [
        #         # 正文常规体和斜体
        #         self.config.fonts.regular,
        #         self.config.fonts.bold,
        #         self.config.fonts.regular + "-Italic",
        #         self.config.fonts.bold + "-Italic",
        #         # 代码常规体和斜体
        #         self.config.fonts.code,
        #         self.config.fonts.code + "-Bold",
        #         self.config.fonts.code + "-Italic",
        #         self.config.fonts.code + "-Bold-Italic"
        #     ]
        #     for font_name in fonts_to_load:
        #         with get_font_path(font_name + ".ttf") as font_path:
        #             pdfmetrics.registerFont(TTFont(font_name, font_path))
        #
        #     pdfmetrics.registerFontFamily(
        #         self.config.fonts.regular,
        #         normal=self.config.fonts.regular,
        #         bold=self.config.fonts.bold,
        #         italic=self.config.fonts.regular + "-Italic",
        #         boldItalic=self.config.fonts.bold + "-Italic",
        #     )
        #     pdfmetrics.registerFontFamily(
        #         self.config.fonts.code,
        #         normal=self.config.fonts.code,
        #         bold=self.config.fonts.code + "-Bold",
        #         italic=self.config.fonts.code + "-Italic",
        #         boldItalic=self.config.fonts.code + "-Bold-Italic",
        #     )
        #
        # except Exception as e:
        #     print(f"CRITICAL: Font loading failed - {e}", file=sys.stderr)
        #     # 字体加载失败是不能容忍的，直接退出或者抛异常
        #     raise e

    def _register_complex_scripts(self):
        """注册内置 Noto 复杂脚本字体；缺失时静默跳过（不影响主字体）。"""
        script_fonts = [FALLBACK_FONT] + [name for name, _ in SCRIPT_FONT_MAP]
        for font_name in script_fonts:
            for filename in (f"{font_name}-Regular.ttf", f"{font_name}.ttf"):
                try:
                    with get_font_path(filename) as font_path:
                        if os.path.exists(str(font_path)):
                            pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
                            break
                except Exception:
                    continue

    def _paint_page_background(self, canvas, doc):
        """按主题 page.background_color 填充页面背景（默认白色时跳过）。"""
        bg = self.config.page.background_color
        if bg and bg.upper() != "#FFFFFF":
            canvas.saveState()
            canvas.setFillColor(colors.HexColor(bg))
            canvas.rect(0, 0, doc.pagesize[0], doc.pagesize[1], stroke=0, fill=1)
            canvas.restoreState()

    def _init_doc_template(self):
        # 解析页面大小
        ps_map = {
            "A4": pagesizes.A4, "A3": pagesizes.A3, "A5": pagesizes.A5,
            "LETTER": pagesizes.LETTER, "LEGAL": pagesizes.LEGAL,
        }
        page_size = ps_map.get(str(self.config.page.size).upper(), pagesizes.A4)
        if self.config.page.orientation == "landscape":
            page_size = pagesizes.landscape(page_size)

        self.doc = SimpleDocTemplate(
            self.filename,
            pagesize=page_size,
            leftMargin=self.config.page.margin_left * mm,
            rightMargin=self.config.page.margin_right * mm,
            topMargin=self.config.page.margin_top * mm,
            bottomMargin=self.config.page.margin_bottom * mm,
            title=self.config.meta.name,
            author=self.config.meta.author,
        )

        # 计算可用宽度
        self.avail_width = page_size[0] - (self.config.page.margin_left + self.config.page.margin_right) * mm

    def try_trigger_autosave(self):
        """
        尝试执行增量保存。
        条件：
        1. 开启了 auto_save_mode
        2. 当前不在嵌套结构中 (引用块内部保存没有意义，因为主story没更新)
        """
        if not self.auto_save_mode:
            return

        # 如果栈不为空，说明正在引用块/容器内部，此时 self.story 并没有更新，此时强行 build 只会得到旧的 PDF，浪费性能，且可能引发并发问题
        if len(self.context_stack) > 0:
            return

        try:
            # 使用切片 [:] 传递副本，防止 build 过程修改了原列表状态，ReportLab 的 build 是比较重的操作
            if len(self.story) > 0 and self.story[-1] and isinstance(self.story[-1], Spacer):
                self.story.pop()
            self.doc.build(
                self.story[:],
                onFirstPage=self._paint_page_background,
                onLaterPages=self._paint_page_background,
            )
        except PermissionError:
            print(f"[Warn] Auto-save failed: File '{self.filename}' is open in another program.")
        except Exception as e:
            print(f"[Warn] Auto-save failed: {e}")
            if "ord() expected a character, but string of length 0 found" in str(e):
                print(self.story[-1])

    def close_katex_render(self):
        """显式关闭资源"""
        if hasattr(self, 'katex_renderer'):
            self.katex_renderer.close()

    # 引用的处理
    def start_quote(self):
        """进入引用，压栈"""
        self.context_stack.append((self.current_story, self.avail_width))
        new_buffer = []
        self.current_story = new_buffer
        # 配置中的缩进值
        q_conf = self.config.styles.quote
        # 缩减可用宽度
        self.avail_width -= (q_conf.left_indent + q_conf.border_width) * mm

    def end_quote(self):
        """退出引用：打包为 Table"""
        if not self.context_stack: return

        # 弹出状态
        quote_content = self.current_story
        parent_story, parent_width = self.context_stack.pop()
        self.current_story = parent_story
        self.avail_width = parent_width

        if not quote_content: return

        # 如果引用内容的最后一个元素是 Spacer，说明它是内层引用留下的尾巴，必须切除。
        while quote_content and isinstance(quote_content[-1], Spacer):
            quote_content.pop()

        # 去除第一段的 spaceBefore
        if quote_content and hasattr(quote_content[0], 'style'):
            first_item = quote_content[0]
            new_style = copy.copy(first_item.style)
            new_style.spaceBefore = 0
            first_item.style = new_style

        # 去除最后一段的 spaceAfter
        if quote_content and hasattr(quote_content[-1], 'style'):
            last_item = quote_content[-1]
            # 如果是 Table (内层引用)，它没有 spaceAfter 属性，忽略即可；如果是 Paragraph，则去尾
            if hasattr(last_item.style, 'spaceAfter'):
                new_style = copy.copy(last_item.style)
                new_style.spaceAfter = 0
                last_item.style = new_style

        # 获取配置
        q_conf = self.config.styles.quote
        border_color = colors.HexColor(q_conf.border_color)

        # hAlign='LEFT' 保证引用块紧贴左侧
        t = Table(
            [[quote_content]],
            colWidths=[self.avail_width],
            splitByRow=1,
            splitInRow=1,
            longTableOptimize=1,
            hAlign='LEFT',
            vAlign='CENTER',
        )

        t.setStyle(TableStyle([
            # 竖线样式
            ('LINEBEFORE', (0, 0), (0, -1), q_conf.border_width, border_color),

            # 缩进控制，四个方向的padding
            ('LEFTPADDING', (0, 0), (-1, -1), q_conf.left_indent),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 11),

            # 强制顶部对齐
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),

            # 调试用：如果还有问题，可以把下面这行解开看格子
            # ('GRID', (0, 0), (-1, -1), 0.5, colors.red),
        ]))

        # 将引用块加入父级
        self.current_story.append(t)

        # 在引用块外部添加 Spacer，该Spacer 作用于当前层级之后，但会被上一层切除
        self.current_story.append(Spacer(1, 4 * mm))

    def _extend_story(self, flowables):
        if not flowables:
            return

        for flowable in flowables:
            if flowable is None:
                continue
            self.current_story.append(flowable)

    def add_heading(self, text: str, level: int, align: str = None):
        flowables = self.heading_renderer.render(text, level, align=align)
        self._extend_story(flowables)
        self.try_trigger_autosave()

    def add_text(self, xml_text: str, align: str = None):
        # 检查当前是否在引用中 (通过栈是否为空判断)
        is_in_quote = len(self.context_stack) > 0

        if is_in_quote:
            # 使用配置中的引用文字颜色
            q_color = self.config.styles.quote.text_color
            # 嵌套一层 font 标签来变色
            # 如果 xml_text 里已经有了 color 设置，内层会覆盖外层，这是合理的
            xml_text = f'<font color="{q_color}">{xml_text}</font>'
        flowables = self.text_renderer.render(xml_text, align=align)
        self._extend_story(flowables)
        self.try_trigger_autosave()

    # 分割线
    def add_horizontal_rule(self):
        """添加水平分隔线"""
        try:
            line_color = colors.HexColor(self.config.colors.border)
        except:
            line_color = colors.lightgrey
        # 创建分隔线
        hr = HRFlowable(
            width="100%",
            thickness=1,
            lineCap='round',
            color=line_color,
            spaceBefore=4 * mm,  # 线条上方的留白
            spaceAfter=4 * mm,  # 线条下方的留白
            hAlign='CENTER',
            vAlign='CENTER',
            dash=None  # 如果想做虚线，可以设为 [2, 4]
        )
        self.current_story.append(hr)
        self.try_trigger_autosave()

    def add_list(self, items: list, is_ordered: bool = False, start_index: int = 1):
        """添加列表"""
        if not items:
            return
        flowables = self.list_renderer.render(items, is_ordered, start_index=start_index)
        self._extend_story(flowables)
        # 列表结束后加一点间距
        self.try_trigger_autosave()

    def add_table(self, table_data: dict):
        """添加表格"""
        flowables = self.table_renderer.render(table_data, avail_width=self.avail_width)
        self._extend_story(flowables)
        self.try_trigger_autosave()

    def add_code(self, code: str, language: str = None):
        """添加代码块"""
        # 传入当前的 self.avail_width，这样嵌套在引用里的代码块会自动变窄
        flowables = self.code_renderer.render(code, language, avail_width=self.avail_width)
        self._extend_story(flowables)

    def add_image(self, image_path: str, alt_text: str = ""):
        """添加图片"""
        # 拦截 SVG 和 shields.io
        if '.svg' in image_path.lower() or 'shields.io' in image_path.lower():
            svg_target = image_path
            lowered = image_path.lower()
            if '.svg' in lowered and not lowered.startswith(('http://', 'https://', 'file://')):
                # Playwright 只能打开 URL，本地 SVG 需要转成 file://
                svg_target = local_path_to_uri(image_path) if os.path.isfile(image_path) else None

            png_bytes, w, h = (
                self.katex_renderer.render_svg_url_to_png(svg_target)
                if svg_target else (None, 0, 0)
            )
            if png_bytes:
                w, h = self.fit_media_size(
                    w,
                    h,
                    max_height=self.get_media_max_height(reserve_height=2 * mm),
                )

                img = Image(io.BytesIO(png_bytes), width=w, height=h)
                self.current_story.append(img)
                return
            else:
                # 如果网络请求失败或截图失败，做文本降级兜底
                self.add_text(f"<font color='gray'>[{alt_text or 'Badge'}]</font>")
                return
        flowables = self.image_renderer.render(
            image_path,
            alt_text,
            avail_width=self.avail_width,
            avail_height=self.get_media_max_height(reserve_height=6 * mm),
        )
        self._extend_story(flowables)

    def rasterize_svg(self, url: str):
        """将 SVG 转换为本地 PNG 文件路径及尺寸"""
        return self.katex_renderer.render_svg_url_to_file(url)

    def add_spacer(self, height_mm: float):
        self.current_story.append(Spacer(1, height_mm * mm))

    def add_page_break(self):
        self.current_story.append(PageBreak())

    def add_formula(self, latex: str):
        """添加行间公式 (Block)"""
        png_bytes, w, h = self.katex_renderer.render_image(latex, is_block=True)

        if png_bytes:
            # 走 KaTeX：公式截图属于不可拆分 Flowable，必须同时受宽高约束
            w, h = self.fit_media_size(
                w,
                h,
                max_height=self.get_media_max_height(reserve_height=6 * mm),
            )

            img = Image(io.BytesIO(png_bytes), width=w, height=h)
            img.hAlign = 'CENTER'
            self.current_story.append(img)
            self.current_story.append(Spacer(1, 4 * mm))
        else:
            # 走matplot
            flowables = self.formula_renderer.render_block(
                latex,
                avail_width=self.avail_width,
                avail_height=self.get_media_max_height(reserve_height=6 * mm),
            )
            self._extend_story(flowables)
            self.try_trigger_autosave()

    def save_pdf(self):
        # print(f"Generating PDF: {self.filename}...")
        # print(f"有{len(self.story)}个story")
        # print(self.story[:5])
        # 去除尾巴的空格
        if len(self.story) > 0 and self.story[-1] and isinstance(self.story[-1], Spacer):
            self.story.pop()
        try:
            self.doc.build(
                self.story,
                onFirstPage=self._paint_page_background,
                onLaterPages=self._paint_page_background,
            )  # 根 story
            clear_temp_files()
        except Exception as e:
            clear_temp_files()
            print(f"Error building PDF: {e}")
            if "ord() expected a character, but string of length 0 found" in str(e):
                print("tips：markdown文件内可能存在超长的行内公式或超出行宽的行间公式，请合理调整间距")
            raise e
