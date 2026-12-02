import re

import emoji
from bs4 import BeautifulSoup
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from .base import BaseRenderer
from ..inherited.SmartInlineImgParagraph import SmartInlineImgParagraph
from ..utils.utils import (
    contains_cjk,
    contains_rtl,
    needs_shaping,
    detect_script,
    shape_mixed_text,
    replace_to_local_twemoji,
    strip_invalid_reportlab_img_tags,
    scale_oversized_inline_imgs,
    MAX_INLINE_IMG_PT,
)


class TextRenderer(BaseRenderer):
    def __init__(self, config, stylesheet):
        super().__init__(config, stylesheet)
        self._init_body_style()

    def _init_body_style(self):
        # ... (保持原样) ...
        if "Body_Text" not in self.styles:
            conf = self.config.styles.body
            align_map = {'LEFT': TA_LEFT, 'CENTER': TA_CENTER, 'RIGHT': TA_RIGHT, 'JUSTIFY': TA_JUSTIFY}

            self.styles.add(ParagraphStyle(
                name="Body_Text",
                fontName=self.config.fonts.regular,
                fontSize=conf.font_size,
                leading=conf.leading,
                alignment=align_map.get(conf.alignment, TA_JUSTIFY),
                spaceAfter=conf.space_after,
                textColor=colors.HexColor(self.config.colors.text_primary),
                wordWrap='CJK',
                splitLongWords=True,
                keepWithNext=False
            ))

    def render(self, xml_text: str, align: str = None, **kwargs):
        # 清洗并修复 HTML 结构
        clean_text = self._sanitize_html_for_reportlab(xml_text).replace("\n", "")
        img_heights = [float(h) for h in re.findall(r'height="([\d\.]+)"', clean_text)]
        max_img_h = max(img_heights) if img_heights else 0
        # 限制行高，避免 Paragraph 超出 frame（约 688pt）
        max_img_h = min(max_img_h, MAX_INLINE_IMG_PT)

        # 获取基础样式
        base_style = self.styles["Body_Text"]
        required_leading = max_img_h + 4

        # 复杂脚本：整段 bidi + 阿拉伯整形 + 按片段切换字体（中英片段保持主字体）
        script = detect_script(clean_text)
        rtl = contains_rtl(clean_text)
        if needs_shaping(clean_text):
            clean_text = shape_mixed_text(clean_text)
            base_style = ParagraphStyle(
                name=f"ScriptBody_{script or 'rtl'}_{id(clean_text)}",
                parent=base_style,
                alignment=TA_RIGHT if rtl else base_style.alignment,
            )

        # align=None 表示沿用主题默认对齐（如 academic 的两端对齐）
        alignment_map = {
            'left': TA_LEFT,
            'center': TA_CENTER,
            'right': TA_RIGHT,
            'justify': TA_JUSTIFY,
        }
        requested_alignment = alignment_map.get(align) if align else None

        # ReportLab 在 JUSTIFY 下对行内图片的宽度计算有缺陷，会把后续文字/图片挤到页面外。
        # 含行内媒体时强制左对齐（显式 center/right 仍保留）。
        effective_alignment = (
            requested_alignment
            if requested_alignment is not None
            else base_style.alignment
        )
        if effective_alignment == TA_JUSTIFY and (
            "<img" in clean_text or "<a" in clean_text or not contains_cjk(clean_text)
        ):
            effective_alignment = TA_LEFT

        # 行高变大，或对齐方式与主题不同，才派生新样式
        needs_new_style = (
            required_leading > base_style.leading
            or effective_alignment != base_style.alignment
        )

        if needs_new_style:
            # 【核心修复：绝对安全的样式派生】
            # 使用 parent 继承，生成一个拥有独立内存地址的临时样式
            final_style = ParagraphStyle(
                name=f"DynamicBodyStyle_{id(clean_text)}_{align}",
                parent=base_style,
                leading=max(required_leading, base_style.leading),
                alignment=effective_alignment,
            )
        else:
            # 如果什么都不需要改，安全地复用全局单例
            final_style = base_style

        if "<img" in clean_text :
            return [SmartInlineImgParagraph(clean_text, final_style)]
        else:
            return [Paragraph(clean_text, final_style)]

    def _sanitize_html_for_reportlab(self, text: str) -> str:
        """
        工程化清洗：
        1. 保护 <img ... />
        2. BS4 结构修复
        3. 还原 img
        4. 清除空标签
        """
        if not text:
            return ""

        # text = emoji.replace_emoji(text, replace=replace_to_twemoji)
        text = emoji.replace_emoji(text, replace=replace_to_local_twemoji)

        # --- [Step 1] 保护 <img /> 标签 ---
        protected_imgs = {}

        def protect_match(match):
            key = f"__IMG_PROTECT_{len(protected_imgs)}__"
            protected_imgs[key] = match.group(0)
            return key

        text_safe = re.sub(r'<img[^>]+>', protect_match, text)

        # --- [Step 2] BS4 清洗 ---
        soup = BeautifulSoup(text_safe, "html.parser")

        # 转换 span -> font
        for tag in soup.find_all("span"):
            if not tag.has_attr("style"):
                tag.unwrap()
                continue

            style_str = tag["style"]
            styles = self._parse_css_style(style_str)

            new_tag = soup.new_tag("font")
            new_tag.extend(tag.contents)

            if "color" in styles:
                new_tag["color"] = styles["color"]
            if "background-color" in styles:
                new_tag["backColor"] = styles["background-color"]
            if "background" in styles:
                new_tag["backColor"] = styles["background"]

            tag.replace_with(new_tag)

        # 白名单过滤
        ALLOWED_TAGS = {'b', 'i', 'u', 'strike', 'sup', 'sub', 'super', 'font', 'a', 'br', 'strong', 'em'}
        for tag in soup.find_all(True):
            if tag.name not in ALLOWED_TAGS:
                tag.unwrap()

        # ReportLab 对 <a>/<font> 的属性白名单非常严格，必须做二次净化。
        for tag in soup.find_all(True):
            if tag.name == "a":
                safe_attrs = {}
                href = (tag.get("href") or "").strip()
                name = (tag.get("name") or "").strip()
                if href:
                    safe_attrs["href"] = href
                if name:
                    safe_attrs["name"] = name
                color = (tag.get("color") or "").strip()
                if re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                    safe_attrs["color"] = color

                if safe_attrs:
                    tag.attrs = safe_attrs
                else:
                    tag.unwrap()
            elif tag.name == "font":
                safe_attrs = {}
                for attr in ("color", "backColor", "backcolor", "face", "size"):
                    value = tag.get(attr)
                    if isinstance(value, str) and value.strip():
                        safe_attrs[attr] = value.strip()
                tag.attrs = safe_attrs
            else:
                tag.attrs = {}

        clean_html = str(soup)

        # --- [Step 3] 还原 <img /> (带空格) ---
        for key, original_img_tag in protected_imgs.items():
            # 确保原始标签一定是自闭合的，并且斜杠前有空格
            tag_content = original_img_tag.strip()

            # 如果是 <img ...> (没闭合) -> <img ... />
            if not tag_content.endswith("/>"):
                tag_content = tag_content.rstrip(">") + "/>"
            elif tag_content.endswith("/>") and not tag_content.endswith("/>"):
                tag_content = tag_content[:-2] + "/>"

            clean_html = clean_html.replace(key, tag_content)

        # --- [Step 4] 最后的防线：清理空标签 ---
        # 空的 font/b/i 标签会导致 CJK Crash，必须清理
        # 使用正则循环清理，直到没有空标签为止 (处理嵌套空标签 <b><i></i></b>)
        # 清理空 font
        clean_html = re.sub(r'<font[^>]*>\s*</font>', '', clean_html)
        # 清理空 b/i/u/strong/em
        clean_html = re.sub(r'<(b|i|u|strong|em)[^>]*>\s*</\1>', '', clean_html)
        # 清理空 a，尤其是被非法属性清洗后变成空壳的情况
        clean_html = re.sub(r'<a[^>]*>\s*</a>', '', clean_html)
        clean_html = re.sub(r'<a\s+name="\s*"\s*/?>', '', clean_html)
        clean_html = strip_invalid_reportlab_img_tags(clean_html)
        clean_html = scale_oversized_inline_imgs(clean_html)
        return clean_html

    def _parse_css_style(self, style_str: str) -> dict:

        """简单的 CSS 解析器: 'color: red; background-color: yellow' -> dict"""
        styles = {}
        if not style_str:
            return styles

        for item in style_str.split(';'):
            if ':' in item:
                key, val = item.split(':', 1)
                styles[key.strip().lower()] = val.strip()
        return styles
