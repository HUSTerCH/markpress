import contextvars
import importlib.resources
import os
import pathlib
import re
import shutil
import tempfile
from contextlib import contextmanager
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup, Tag, Comment

APP_TMP = os.path.join(tempfile.gettempdir(), "markpress")

# 每次转换使用独立临时目录（Web 并发请求 / 批量任务互不干扰）
_TEMP_DIR = contextvars.ContextVar("markpress_temp_dir", default=None)


def get_temp_dir() -> str:
    """当前转换的临时目录；不在转换上下文中时回退到全局 APP_TMP。"""
    return _TEMP_DIR.get() or APP_TMP


@contextmanager
def conversion_temp_dir(prefix: str = "markpress_conv_"):
    """为一次转换创建独立临时目录，结束后整体删除。"""
    os.makedirs(APP_TMP, exist_ok=True)
    path = tempfile.mkdtemp(prefix=prefix, dir=APP_TMP)
    token = _TEMP_DIR.set(path)
    try:
        yield path
    finally:
        _TEMP_DIR.reset(token)
        shutil.rmtree(path, ignore_errors=True)


def local_path_to_uri(path: str) -> str:
    """把本地文件路径转成 file:// URI（供 Playwright 打开本地 SVG）。"""
    return pathlib.Path(path).resolve().as_uri()


def resolve_local_image_path(src: str, base_dir: str, image_root: str = None):
    """
    将 Markdown 中的本地图片引用解析为实际文件路径。

    - 去掉 query/fragment 并做 URL 解码（支持 %20 等）
    - 相对路径基于 base_dir 解析，绝对路径原样使用
    - image_root 不为空时，只允许 image_root 内的文件（Web 上传场景防止读取任意本地文件）

    返回存在的文件路径；无法解析或文件不存在时返回 None。
    """
    if not src:
        return None

    raw = src.strip()
    if raw.lower().startswith("file://"):
        candidate = unquote(urlparse(raw).path)
    else:
        raw = raw.split("#", 1)[0].split("?", 1)[0]
        raw = unquote(raw)
        if not raw:
            return None
        candidate = raw if os.path.isabs(raw) else os.path.join(base_dir, raw)

    # realpath 解析符号链接，防止通过目录内符号链接逃逸出 image_root
    candidate = os.path.realpath(os.path.abspath(os.path.expanduser(candidate)))

    if image_root is not None:
        root = os.path.realpath(os.path.abspath(os.path.expanduser(image_root)))
        try:
            if os.path.commonpath([candidate, root]) != root:
                return None
        except ValueError:
            return None

    return candidate if os.path.isfile(candidate) else None


@contextmanager
def get_font_path(filename: str):
    """获取 assets/fonts 下文件的绝对路径。"""
    # 对应 src/markpress/assets/fonts 目录
    # 下同
    ref = importlib.resources.files('markpress.assets.fonts') / filename
    with importlib.resources.as_file(ref) as path:
        if not path.exists():
            raise FileNotFoundError(f"Font missing: {filename} in {path}")
        yield str(path)


@contextmanager
def get_theme_path(filename: str):
    ref = importlib.resources.files('markpress.assets.themes') / filename
    with importlib.resources.as_file(ref) as path:
        if not path.exists():
            raise FileNotFoundError(f"Theme missing: {filename} in {path}")
        yield str(path)


@contextmanager
def get_katex_path():
    ref = importlib.resources.files('markpress.assets') / 'katex'
    with importlib.resources.as_file(ref) as path:
        if not path.exists():
            raise FileNotFoundError(f"KaTeX assets directory missing at: {path}")
        yield str(path)


@contextmanager
def get_twemoji_path():
    ref = importlib.resources.files('markpress.assets') / 'twemoji_72'
    with importlib.resources.as_file(ref) as path:
        if not path.exists():
            raise FileNotFoundError(f"twemoji assets directory missing at: {path}")
        yield str(path)


def clear_temp_files():
    """只清理当前转换临时目录中的 tmp*.png，避免删除其他并发转换的文件。"""
    target = get_temp_dir()
    print(f"清理临时文件夹：{target}")
    try:
        entries = os.listdir(target)
    except FileNotFoundError:
        return
    for f in entries:
        if f.startswith("tmp") and f.endswith(".png"):
            try:
                os.remove(os.path.join(target, f))
            except OSError:
                pass


def get_raw_text(tokens: list) -> str:
    """递归提取 tokens 中的纯文本，剥离所有嵌套结构"""
    res = ""
    if not tokens: return res
    for tok in tokens:
        if 'raw' in tok:
            res += tok['raw']
        if 'children' in tok:
            res += get_raw_text(tok['children'])
    return res


_CJK_RE = re.compile(r'[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uac00-\ud7af]')

# 复杂脚本：主字体（HarmonySC）不含这些字形，需要按脚本切换字体
SCRIPT_FONT_MAP = (
    ("NotoSansEthiopic", re.compile(r'[\u1200-\u137f]')),
    ("NotoSansArmenian", re.compile(r'[\u0530-\u058f]')),
    ("NotoSansGeorgian", re.compile(r'[\u10a0-\u10ff\u2d00-\u2d2f]')),
    ("NotoSansCanadianAboriginal", re.compile(r'[\u1400-\u167f\u18b0-\u18ff]')),
    ("NotoSansCherokee", re.compile(r'[\u13a0-\u13ff\uab70-\uabbf]')),
    ("NotoSansArabic", re.compile(r'[\u0600-\u06ff\u0750-\u077f\ufb50-\ufdff\ufe70-\ufeff]')),
    ("NotoSansHebrew", re.compile(r'[\u0590-\u05ff\ufb1d-\ufb4f]')),
    ("NotoSansDevanagari", re.compile(r'[\u0900-\u097f\ua8e0-\ua8ff]')),
    ("NotoSansBengali", re.compile(r'[\u0980-\u09ff]')),
    ("NotoSansGurmukhi", re.compile(r'[\u0a00-\u0a7f]')),
    ("NotoSansGujarati", re.compile(r'[\u0a80-\u0aff]')),
    ("NotoSansOriya", re.compile(r'[\u0b00-\u0b7f]')),
    ("NotoSansTamil", re.compile(r'[\u0b80-\u0bff]')),
    ("NotoSansTelugu", re.compile(r'[\u0c00-\u0c7f]')),
    ("NotoSansKannada", re.compile(r'[\u0c80-\u0cff]')),
    ("NotoSansMalayalam", re.compile(r'[\u0d00-\u0d7f]')),
    ("NotoSansSinhala", re.compile(r'[\u0d80-\u0dff]')),
    ("NotoSansThai", re.compile(r'[\u0e00-\u0e7f]')),
    ("NotoSansLao", re.compile(r'[\u0e80-\u0eff]')),
    ("NotoSansMyanmar", re.compile(r'[\u1000-\u109f\uaa60-\uaa7f]')),
    ("NotoSansKhmer", re.compile(r'[\u1780-\u17ff\u19e0-\u19ff]')),
    ("NotoSansTibetan", re.compile(r'[\u0f00-\u0fff]')),
    ("NotoSansSamaritan", re.compile(r'[\u0800-\u083f]')),
    ("NotoSansMandaic", re.compile(r'[\u0840-\u085f]')),
    ("NotoSansOldSouthArabian", re.compile(r'[\U00010a60-\U00010a7f]')),
    ("NotoSansOldNorthArabian", re.compile(r'[\U00010a80-\U00010a9f]')),
    ("NotoSansPhoenician", re.compile(r'[\U00010900-\U0001091f]')),
    ("NotoSansImperialAramaic", re.compile(r'[\U00010840-\U0001085f]')),
    ("NotoSansOldTurkic", re.compile(r'[\U00010c00-\U00010c4f]')),
    ("NotoSansSoraSompeng", re.compile(r'[\U000110d0-\U000110ff]')),
    ("NotoSansThaana", re.compile(r'[\u0780-\u07bf]')),
    ("NotoSansSyriac", re.compile(r'[\u0700-\u074f\u0860-\u086f]')),
    ("NotoSansBuginese", re.compile(r'[\u1a00-\u1a1f]')),
    ("NotoSansAdlam", re.compile(r'[\U0001e900-\U0001e95f]')),
    ("NotoSansBalinese", re.compile(r'[\u1b00-\u1b7f]')),
    ("NotoSansBatak", re.compile(r'[\u1bc0-\u1bff]')),
    ("NotoSansGlagolitic", re.compile(r'[\u2c00-\u2c5f]')),
    ("NotoSansMongolian", re.compile(r'[\u1800-\u18af]')),
    ("NotoSansTifinagh", re.compile(r'[\u2d30-\u2d7f]')),
    ("NotoSansKaithi", re.compile(r'[\U00011080-\U000110cf]')),
    ("NotoSansKR", re.compile(r'[\u1100-\u11ff\u3130-\u318f\uac00-\ud7af]')),
    ("NotoSansMath", re.compile(r'[\u2190-\u21ff\u2200-\u22ff\u27c0-\u27ef\u2980-\u29ff]')),
    ("NotoSansSymbols2", re.compile(r'[\u2300-\u23ff\u25a0-\u25ff\u2600-\u26ff\u2700-\u27bf\u2b00-\u2bff]')),
)
_RTL_RE = re.compile(r'[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]')


def detect_script(text: str):
    """返回文本主要使用的复杂脚本字体名；没有则返回 None。"""
    if not text:
        return None
    for font_name, pattern in SCRIPT_FONT_MAP:
        if pattern.search(text):
            return font_name
    return None


def contains_rtl(text: str) -> bool:
    return bool(_RTL_RE.search(text or ""))


def needs_shaping(text: str) -> bool:
    """文本是否含复杂脚本或主字体缺失的字形。"""
    if not text:
        return False
    if contains_rtl(text) or detect_script(text):
        return True
    for ch in text:
        if ord(ch) > 0x00FF and not ch.isspace() and not font_has_char("HarmonySC", ch):
            return True
    return False


def _apply_bidi(text: str) -> str:
    """RTL 文本按 bidi 算法重排到视觉顺序（ReportLab 不做 bidi）。"""
    try:
        from bidi.algorithm import get_display
        return get_display(text)
    except Exception:
        return text


def _reshape_arabic(text: str) -> str:
    try:
        import arabic_reshaper
        return arabic_reshaper.reshape(text)
    except Exception:
        return text


# 兜底字体：主字体缺失字形时逐字符回退（覆盖扩展拉丁/西里尔等）
FALLBACK_FONT = "NotoSans"

_CMAP_CACHE = {}


def _font_cmap(font_name: str):
    cached = _CMAP_CACHE.get(font_name)
    if cached is not None:
        return cached
    cmap = set()
    try:
        from fontTools.ttLib import TTFont
        from .fonts_manager import FONT_ASSET_DIR
        candidates = [
            FONT_ASSET_DIR / f"{font_name}.ttf",
            FONT_ASSET_DIR / f"{font_name}-Regular.ttf",
        ]
        for path in candidates:
            if path.exists():
                cmap = set(TTFont(str(path)).getBestCmap())
                break
    except Exception:
        cmap = set()
    _CMAP_CACHE[font_name] = cmap
    return cmap


def font_has_char(font_name: str, ch: str) -> bool:
    cmap = _font_cmap(font_name)
    return (not cmap) or (ord(ch) in cmap)


def _script_for_char(ch: str):
    for font_name, pattern in SCRIPT_FONT_MAP:
        if pattern.match(ch):
            return font_name
    # 主字体没有该字形时回退到 NotoSans（扩展拉丁/西里尔/高加索字母等）
    if not ch.isascii() and not ch.isspace() and not font_has_char("HarmonySC", ch):
        if font_has_char(FALLBACK_FONT, ch):
            return FALLBACK_FONT
    return None


def shape_text_for_pdf(plain_text: str, script: str, rtl: bool) -> str:
    """纯文本 -> 适合 ReportLab 绘制的顺序与字形（不处理字体切换）。"""
    if not plain_text:
        return plain_text
    if script == "NotoSansArabic":
        plain_text = _reshape_arabic(plain_text)
    if rtl:
        plain_text = _apply_bidi(plain_text)
    return plain_text


def _shape_plain_run(text: str) -> str:
    """整形/重排一段不含标签的纯文本，并按脚本包裹 <font face>。"""
    if not text:
        return text
    if detect_script(text) == "NotoSansArabic":
        text = _reshape_arabic(text)
    if contains_rtl(text):
        text = _apply_bidi(text)

    runs = []
    current_font = None
    buffer = []

    def flush():
        if not buffer:
            return
        chunk = "".join(buffer)
        if current_font:
            runs.append(f'<font face="{current_font}">{chunk}</font>')
        else:
            runs.append(chunk)
        buffer.clear()

    for ch in text:
        font = _script_for_char(ch)
        if font != current_font:
            flush()
            current_font = font
        buffer.append(ch)
    flush()
    return "".join(runs)


_TAG_SPLIT_RE = re.compile(r'(<[^>]+>)')


def shape_mixed_text(text: str) -> str:
    """
    把含复杂脚本的文本转换为 ReportLab XML：
    - 只处理标签外的纯文本（避免反转 <a>/<font> 等标签本身）
    - 每个文本片段内做阿拉伯整形 + bidi 重排
    - 连续的同脚本片段包上 <font face="...">，与中英片段混排
    """
    if not text:
        return text
    if not needs_shaping(text):
        return text

    parts = _TAG_SPLIT_RE.split(text)
    out = []
    for part in parts:
        if not part:
            continue
        if part.startswith("<") and part.endswith(">"):
            out.append(part)
        else:
            out.append(_shape_plain_run(part))
    return "".join(out)

def contains_cjk(text: str) -> bool:
    """是否包含 CJK（汉字/假名/谚文）字符。"""
    return bool(_CJK_RE.search(text or ""))


def slugify(text: str) -> str:
    """
    1:1 完美复刻 GitHub 风格的锚点 ID 生成算法
    """
    # 1. 转小写
    text = text.lower()

    # 2. 将所有空格精确替换为连字符 (不合并连续空格)
    text = text.replace(' ', '-')

    # 3. 移除除了字母、数字、汉字、连字符和下划线之外的所有字符
    # \w 包含字母数字下划线, \u4e00-\u9fff 包含汉字, - 是连字符
    text = re.sub(r'[^\w\u4e00-\u9fff-]', '', text)

    return text


def replace_to_twemoji(chars, data_dict):
    # Twemoji 的文件命名法：Unicode Hex 连字符拼接，并剔除 0xfe0f (不可见变体选择器)
    hex_str = '-'.join(f"{ord(c):x}" for c in chars if ord(c) != 0xfe0f)
    # 使用 jsdelivr CDN 提供的 twemoji 标准图库 (PNG 格式渲染最快)
    url = f"https://cdn.jsdelivr.net/gh/jdecked/twemoji@latest/assets/72x72/{hex_str}.png"

    # 高度设为 12，valign 设为 -2 恰好可以与中文字体基线完美对齐
    return f'<img src="{url}" width="12.01" height="12.01" valign="-2.01" />'

def replace_to_local_twemoji(chars, data_dict):
    hex_str = '-'.join(f"{ord(c):x}" for c in chars if ord(c) != 0xfe0f)
    with get_twemoji_path() as twemoji_path:
        local_img_path = os.path.join(twemoji_path, f"{hex_str}.png")

    # 如果本地没这个表情（比如刚出的新 Emoji），降级为空或占位符
    if not os.path.exists(local_img_path):
        return ""  # 或者返回一个默认的问号图片路径

    return f'<img src="{local_img_path}" width="12.01" height="12.01" valign="-2.01" />'

def strip_front_matter(md_text: str) -> str:
    """
    硬核防线：精准切除文件头部的 YAML Front Matter。
    使用 \\A 确保绝对只匹配文件的第一行，绝不误伤正文里的 Markdown 分割线。
    """
    pattern = re.compile(r'\A---\n.*?\n---\n', re.DOTALL)
    return pattern.sub('', md_text)


def strip_invalid_reportlab_img_tags(text: str) -> str:
    """
    移除会触发 ReportLab `paraparser` 崩溃的无效 <img> 标签。
    1. 过滤缺少非空 src 的情况，例如 <img/>
    2. 过滤找不到的绝对本地路径，避免构建阶段才抛 `Cannot open resource`
    3. 重建标签，只保留 ReportLab 支持的属性（height, src, valign, width）
    """
    if not text:
        return ""

    def _extract_attr(tag: str, attr: str) -> str:
        quoted = re.search(rf'\b{attr}\s*=\s*(["\'])(.*?)\1', tag, re.IGNORECASE)
        if quoted:
            return quoted.group(2).strip()

        unquoted = re.search(rf'\b{attr}\s*=\s*([^\s/>]+)', tag, re.IGNORECASE)
        if unquoted:
            return unquoted.group(1).strip()

        return ""

    def _escape_attr(value: str) -> str:
        return value.replace("&", "&amp;").replace('"', "&quot;")

    def _is_supported_src(src: str) -> bool:
        lowered = src.lower()
        if lowered.startswith(("http://", "https://", "data:")):
            return True
        if os.path.isabs(src):
            return os.path.exists(src)
        return True

    def keep_valid_img(match):
        tag = match.group(0)
        src = _extract_attr(tag, "src")
        if not src or not _is_supported_src(src):
            return ""

        attrs = [("src", src)]
        for attr in ("width", "height", "valign"):
            value = _extract_attr(tag, attr)
            if value:
                attrs.append((attr, value))

        rebuilt = " ".join(f'{name}="{_escape_attr(value)}"' for name, value in attrs)
        return f"<img {rebuilt}/>"

    return re.sub(r'<img\b[^>]*>', keep_valid_img, text, flags=re.IGNORECASE)


# 单帧高度约 688pt，内联图片需限制在此以内
MAX_INLINE_IMG_PT = 450


def scale_oversized_inline_imgs(text: str, max_pt: float = MAX_INLINE_IMG_PT) -> str:
    """
    缩放超大的内联 <img>，避免 Paragraph 高度超过 frame 导致 ReportLab 报错。
    """
    if not text or "<img" not in text:
        return text

    def _scale_img(match):
        tag = match.group(0)
        w = re.search(r'width\s*=\s*["\']([\d\.]+)["\']', tag, re.I)
        h = re.search(r'height\s*=\s*["\']([\d\.]+)["\']', tag, re.I)
        if not w or not h:
            return tag
        try:
            wv, hv = float(w.group(1)), float(h.group(1))
        except (ValueError, TypeError):
            return tag
        if wv <= max_pt and hv <= max_pt:
            return tag
        scale = min(max_pt / wv, max_pt / hv, 1.0)
        nw, nh = round(wv * scale, 1), round(hv * scale, 1)
        tag = re.sub(r'width\s*=\s*["\'][^"\']*["\']', f'width="{nw}"', tag, flags=re.I)
        tag = re.sub(r'height\s*=\s*["\'][^"\']*["\']', f'height="{nh}"', tag, flags=re.I)
        return tag

    return re.sub(r'<img\b[^>]*>', _scale_img, text, flags=re.IGNORECASE)


def optimize_ast_html_blocks(tokens: list) -> list:
    """
    AST 核心中间件：
    1. 缝合被 Markdown 规范错切的 HTML 碎块。
    2. 使用 DOM 树解析，按“根 HTML 标签”重新精准切割。
    """
    if not tokens:
        return []

    optimized = []
    html_buffer = []

    def flush_html_buffer():
        """执行重组与切割手术"""
        if not html_buffer:
            return

        merged_html = "".join(html_buffer)

        # 核心逻辑：利用 BS4 的容错解析能力，把字符串还原为严格的 DOM 树
        soup = BeautifulSoup(merged_html, 'html.parser')

        # 遍历根节点
        for child in soup.contents:
            if isinstance(child, Tag):
                # 完整的 HTML 标签块
                optimized.append({'type': 'block_html', 'raw': str(child)})
            elif isinstance(child, Comment):
                # 拦截注释对象，手动复原 外壳
                # 这样后续的 _process_block_html 里的正则清理就能精准定位并安全销毁它，而不会污染正文
                optimized.append({'type': 'block_html', 'raw': f''})
            else:
                # 纯文本或其他字符
                text = str(child).strip()
                if text:
                    optimized.append({'type': 'block_html', 'raw': text})

        html_buffer.clear()

    for tok in tokens:
        t_type = tok.get('type')

        if t_type == 'block_html':
            html_buffer.append(tok.get('raw', ''))
        elif t_type == 'blank_line' and html_buffer:
            # 维持收集状态
            html_buffer.append('\n\n')
        else:
            # 遇到正规 Markdown 节点，清空并结算缓冲池
            flush_html_buffer()

            # 递归处理子节点
            if 'children' in tok and tok['children']:
                tok['children'] = optimize_ast_html_blocks(tok['children'])

            optimized.append(tok)

    # 循环结束，最后结算一次
    flush_html_buffer()

    return optimized
