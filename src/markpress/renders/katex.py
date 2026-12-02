import json
from pathlib import Path
from typing import Any, List
import os
import tempfile

from playwright.sync_api import sync_playwright
from reportlab.platypus import Flowable

from .base import BaseRenderer
from ..utils.utils import get_katex_path, get_temp_dir, APP_TMP

# CSS 像素(96 DPI) -> PDF Point 的统一换算系数
PX_TO_PT = 0.75


class KatexRenderer(BaseRenderer):
    def render(self, data: Any, **kwargs) -> List[Flowable]:
        pass

    def __init__(self, config, stylesheet):
        super().__init__(config, stylesheet)

        with get_katex_path() as katex_root:
            self.assets_dir = Path(katex_root)
            self.js_path = self.assets_dir / "katex.min.js"
            self.css_path = self.assets_dir / "katex.min.css"

            if not self.js_path.exists():
                raise FileNotFoundError(f"KaTeX JS missing: {self.js_path}")

        # 2. 初始化 Playwright (单例模式，避免每个公式都重启浏览器)
        self.playwright = None
        self.browser = None
        self.page = None
        self.svg_page = None
        # 公式渲染缓存：同一 LaTeX 只渲染一次（教材中重复率可达 50%+）
        self._formula_cache = {}
        self._init_browser()

    def _init_browser(self):
        print("Initializing KaTeX Rendering Engine (Playwright)...")
        self.playwright = sync_playwright().start()

        # 优先使用 Playwright 自带的 Chromium（版本可控、并发启动更稳定），
        # 未安装时再回退到系统 Chrome / Edge，最后走自动安装。
        browser_channels = [None, "chrome", "msedge"]

        self.browser = None

        # --- [阶段一]：尝试利用本地已安装的浏览器 ---
        for channel in browser_channels:
            try:
                # print(f"Trying to launch browser: {channel if channel else 'Bundled Chromium'}...")
                self.browser = self.playwright.chromium.launch(
                    headless=True,
                    channel=channel
                )
                print(f"[MarkPress] Successfully launched: {channel if channel else 'Bundled Chromium'}")
                break  # 成功启动，跳出循环
            except Exception:
                # 当前 channel 启动失败，继续尝试下一个
                continue

        # --- [阶段二]：如果所有本地浏览器都失败，执行自动安装 ---
        if self.browser is None:
            print("[MarkPress] No suitable browser found.")
            print("[MarkPress] Auto-installing Playwright Chromium kernel (approx 130MB)...")

            try:
                import sys, subprocess
                env = os.environ.copy()
                # 先尝试国内镜像，失败则回退官方源（npmmirror 可能未同步最新版本）
                download_hosts = [
                    "https://npmmirror.com/mirrors/playwright/",
                    None,  # 官方源
                ]
                installed = False
                for host in download_hosts:
                    try:
                        if host:
                            env["PLAYWRIGHT_DOWNLOAD_HOST"] = host
                        else:
                            env.pop("PLAYWRIGHT_DOWNLOAD_HOST", None)
                        subprocess.check_call(
                            [sys.executable, "-m", "playwright", "install", "chromium"],
                            env=env
                        )
                        installed = True
                        break
                    except subprocess.CalledProcessError:
                        if host:
                            print("[MarkPress] npmmirror failed, retrying with official source...")
                        else:
                            raise

                if not installed:
                    raise RuntimeError("playwright install chromium failed")

                print("[MarkPress] Browser kernel installed successfully.")
                # 安装完后，再次尝试启动 (不带 channel，使用刚下载的 bundled chromium)
                self.browser = self.playwright.chromium.launch(headless=True)

            except Exception as e:
                print(f"[CRITICAL] Failed to launch KaTeX engine: {e}")
                print("Hint: You can try running 'playwright install chromium' manually.")
                raise e

        self.page = self.browser.new_page(device_scale_factor=3)

        html_path = Path(APP_TMP) / "_katex_env.html"

        # 获取静态资源的 file:// URL，必须保证以 / 结尾
        base_url = self.assets_dir.as_uri()
        if not base_url.endswith('/'):
            base_url += '/'

        html_content = f"""
                <!DOCTYPE html>
                <html>
                <head>
                    <base href="{base_url}">
                    <link rel="stylesheet" href="katex.min.css">
                    <script src="katex.min.js"></script>
                    <style>
                        body {{ margin: 0; padding: 0; background: transparent; }}
                        #container {{ display: inline-block; padding: 1px; }}
                    </style>
                </head>
                <body>
                    <div id="container"></div>
                </body>
                </html>
                """

        # 写入临时目录
        html_path.write_text(html_content, encoding="utf-8")

        # 让无头浏览器访问真实的本地文件
        # 因为此时页面是 file:// 协议，且 base 指向了 assets 目录，字体加载将 100% 成功
        self.page.goto(html_path.as_uri(), wait_until="networkidle")

        # 等待 katex 对象在 window 中可用
        try:
            self.page.wait_for_function("() => typeof katex !== 'undefined'", timeout=5000)
            print("KaTeX Engine Loaded Successfully.")
        except Exception as e:
            print(f"CRITICAL: KaTeX JS failed to load via base_url: {base_url}")
            raise e
        # # 通过 API 注入引用资源,先设置一个空的骨架 HTML
        # self.page.set_content("""
        # <!DOCTYPE html>
        # <html>
        # <head>
        #     <style>
        #         body { margin: 0; padding: 0; background: transparent; }
        #         #container { display: inline-block; padding: 1px; }
        #     </style>
        # </head>
        # <body>
        #     <div id="container"></div>
        # </body>
        # </html>
        # """)
        #
        # # 注入 CSS (阻塞式)
        # self.page.add_style_tag(path=str(self.css_path))
        #
        # # 注入 JS (阻塞式)Playwright 会自动处理文件读取和执行等待
        # self.page.add_script_tag(path=str(self.js_path))
        #
        # # 等待 katex 对象在 window 中可用,如果这一步超时，说明 JS 文件本身有问题（路径错或文件坏）
        # try:
        #     self.page.wait_for_function("() => typeof katex !== 'undefined'", timeout=5000)
        #     print("KaTeX Engine Loaded Successfully.")
        # except Exception as e:
        #     print(f"CRITICAL: KaTeX JS failed to load. Path: {self.js_path}")
        #     raise e

    def preload_formulas(self, items, batch_size: int = 60):
        """批量预热公式渲染：一次 JS 渲染 + 单次截图 + 本地切图。

        items: 可迭代的 (latex, is_block) 元组。已缓存/已渲染的会被跳过。
        失败时静默降级——后续 render_image 会走单条路径。
        """
        from PIL import Image as PILImage
        import io as _io

        pending = [(l, bool(b)) for l, b in items if (l, bool(b)) not in self._formula_cache]
        if not pending:
            return 0
        # 去重保序
        seen = set()
        unique = []
        for item in pending:
            if item in seen:
                continue
            seen.add(item)
            unique.append(item)

        done = 0
        page = self.page
        for start in range(0, len(unique), batch_size):
            batch = unique[start:start + batch_size]
            try:
                page.evaluate(
                    """(items) => {
                        const host = document.getElementById('container');
                        host.innerHTML = '';
                        host.style.display = 'block';
                        host.innerHTML = items.map(([tex, block]) =>
                            '<div class="__k" style="display:block;padding:1px">' +
                            katex.renderToString(tex, {displayMode: block, throwOnError: false}) +
                            '</div>').join('');
                    }""",
                    [[tex, block] for tex, block in batch],
                )
                rects = page.evaluate(
                    """() => {
                        const host = document.getElementById('container').getBoundingClientRect();
                        const els = Array.from(document.querySelectorAll('.__k')).map(el => {
                            const r = el.getBoundingClientRect();
                            return [r.x - host.x, r.y - host.y, r.width, r.height];
                        });
                        return {host: [host.x, host.y, host.width, host.height], rects: els};
                    }"""
                )
                hx, hy, hw, hh = rects["host"]
                if hw <= 0 or hh <= 0:
                    continue
                shot = page.screenshot(
                    clip={"x": hx, "y": hy, "width": hw, "height": hh},
                    type="png",
                )
                sheet = PILImage.open(_io.BytesIO(shot)).convert("RGBA")
                scale = sheet.width / hw if hw else PX_TO_PT
                for (tex, block), r in zip(batch, rects["rects"]):
                    x, y, w, h = r
                    if w <= 0 or h <= 0:
                        continue
                    box = (int(x * scale), int(y * scale),
                           int((x + w) * scale), int((y + h) * scale))
                    crop = sheet.crop(box)
                    buf = _io.BytesIO()
                    crop.save(buf, format="PNG")
                    # 留出与单条渲染一致的 1px padding 语义
                    self._formula_cache[(tex, block)] = (
                        buf.getvalue(), w * PX_TO_PT, h * PX_TO_PT
                    )
                    done += 1
                page.evaluate("document.getElementById('container').innerHTML = ''")
            except Exception as e:
                print(f"[Warn] KaTeX 批量预热失败，回退单条渲染：{e}")
        return done

    def render_image(self, latex: str, is_block: bool = False):
        """调用 JS 渲染 LaTeX，并截图（带缓存）。"""
        key = (latex, bool(is_block))
        cached = self._formula_cache.get(key)
        if cached is not None:
            return cached
        result = self._render_image_uncached(latex, is_block)
        # 只缓存成功结果
        if result[0]:
            self._formula_cache[key] = result
        return result

    def _render_image_uncached(self, latex: str, is_block: bool = False):
        try:
            # 准备 JS 代码
            # throwOnError: false 防止 JS 报错导致程序崩
            display_mode = "true" if is_block else "false"
            # 用 JSON 字符串字面量传递 LaTeX：反引号 / ${ 不会再破坏 JS 模板字符串
            latex_literal = json.dumps(latex)
            js_script = f"""
                katex.render({latex_literal}, document.getElementById('container'), {{
                    displayMode: {display_mode},
                    throwOnError: false
                }});
            """

            # 执行渲染
            self.page.evaluate(js_script)

            # 等待容器尺寸稳定 (KaTeX 渲染很快，通常不需要 wait，但为了保险)
            # 获取元素的 bounding box
            locator = self.page.locator("#container")
            box = locator.bounding_box()

            if not box or box['width'] == 0:
                raise ValueError("Rendered empty box")

            # 截图，返回 bytes，path=None 表示直接返回二进制
            png_bytes = locator.screenshot(type="png", omit_background=True)

            # 5. 清理 DOM 以便下次使用
            self.page.evaluate("document.getElementById('container').innerHTML = ''")

            # 6. 计算 PDF 中的尺寸 (Point)
            # box 尺寸是 CSS 像素（96 DPI），PDF Point = px * 72 / 96
            width_pt = box['width'] * PX_TO_PT
            height_pt = box['height'] * PX_TO_PT

            return png_bytes, width_pt, height_pt

        except Exception as e:
            print(f"KaTeX Render Error Happens: {e}")
            return None, 0, 0

    def _get_svg_page(self):
        """SVG 光栅化使用独立页面，避免把 KaTeX 环境页导航走。"""
        if self.svg_page is None or self.svg_page.is_closed():
            self.svg_page = self.browser.new_page(device_scale_factor=3)
        return self.svg_page

    def render_svg_url_to_png(self, url: str):
        """
        光栅化：让 Chromium 打开 SVG 链接并截图为 PNG
        """
        if not self.browser:
            return None, 0, 0

        try:
            # 使用独立页面，保证 KaTeX 环境页不被导航破坏
            page = self._get_svg_page()
            page.goto(url, wait_until="networkidle")

            # 定位页面上的 svg 元素 (通常浏览器直接打开 svg 文件，根节点就是 svg)
            locator = page.locator("svg").first
            box = locator.bounding_box()

            if not box:
                return None, 0, 0

            # 截图为 PNG 内存流
            png_bytes = locator.screenshot(type="png", omit_background=True)

            # 转换为 ReportLab 的 Point 单位
            width_pt = box['width'] * PX_TO_PT
            height_pt = box['height'] * PX_TO_PT

            return png_bytes, width_pt, height_pt

        except Exception as e:
            print(f"[Warn] Failed to rasterize SVG {url}: {e}")
            return None, 0, 0

    def render_svg_url_to_file(self, url: str):
        """光栅化 SVG 并保存为临时文件供行内标签调用"""

        png_bytes, w, h = self.render_svg_url_to_png(url)
        if not png_bytes:
            return None, 0, 0

        # 写入临时文件
        fd, path = tempfile.mkstemp(suffix=".png", dir=get_temp_dir())
        with os.fdopen(fd, "wb") as f:
            f.write(png_bytes)

        return path, w, h

    # def close(self):
    #     print("关闭Katex渲染器.")
    #     if self.browser:
    #         self.browser.close()
    #     if self.playwright:
    #         self.playwright.stop()

    def close(self):
        print("关闭 KaTeX 渲染引擎...")
        try:
            if self.svg_page:
                self.svg_page.close()
                self.svg_page = None
            if self.browser:
                self.browser.close()
                self.browser = None
            if self.playwright:
                self.playwright.stop()
                self.playwright = None
        except Exception as e:
            print(f"关闭渲染器时出错: {e}")
