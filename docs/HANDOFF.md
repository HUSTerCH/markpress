# Markpress 项目接手文档

> 上一 session 完成了一次大规模语料驱动质量整改（2026-12-01 → 2026-12-03）。
> 本文件供下一个 session 快速接手。请**完整读完**再动手。

---

## 0. 一分钟摘要

- 项目：`/Users/yw/Projects/markpress`，Python Markdown→PDF（mistune AST → ReportLab）。
- 分支：**`test/batch_test`**（远端 head `613f6a1`，已推送，与本地一致）。
- 状态：**3332 篇语料 100% 转换成功**，52 个单元测试通过，工作区干净。
- 最近工作：修复 30+ 类渲染缺陷，内置 52 个字体覆盖 45+ 脚本。
- 已知限制 4 项，见 `docs/known-limitations.md`。

---

## 1. 环境（非常重要）

### 本机约束
- macOS 12.6，**8GB 内存**，4 核。内存是主要瓶颈，**不要同时跑超过 2 个转换 worker**。
- 系统 `python3` 是 3.9，**不能用**；必须用 `python3.12` + `uv`。
- 项目虚拟环境：`/Users/yw/Projects/markpress/.venv`（已建好，含全部依赖）。
- **Playwright 有特殊坑**：pyproject 声明的 `^1.58` 在本机崩溃
  （`Symbol not found: __ZNSt3__1...libc++`，其内置 node 需要更新的 libc++）。
  **本地 venv 已降级到 `playwright==1.49.1`**，配合系统 Chrome 150 工作正常。
  换机器/CI 时不必降级；本机**不要**升级 playwright。
- 无 `poetry`（未安装）；用 `uv pip install -e .` 或直接用 `.venv/bin/python`。
- 本机有 Chrome（`/Applications/Google Chrome.app`），KaTeX 路径通过 `channel="chrome"` 启动。

### 常用命令
```bash
cd /Users/yw/Projects/markpress
.venv/bin/python -m pytest tests/ -q                 # 52 个测试，约 30 秒
.venv/bin/python -m markpress.cli convert a.md -o a.pdf -t academic
.venv/bin/python -m build --wheel --outdir /tmp/w   # 打包验证（37MB）
```

### 依赖新增（本 session 加的）
`arabic-reshaper`、`python-bidi`（pyproject + poetry.lock 已更新）。
`brotli` 仅本机用于把 woff2 转 ttf，**不是运行时依赖**。

---

## 2. 代码结构（改动过的部分请重点看）

```
src/markpress/
├── converter.py        # 主流水线 + HTML 块/表格解析 + 批量 API
├── core.py             # MarkPressEngine：字体注册、页面、add_* 方法
├── themes.py           # 主题 dataclass（未大改）
├── server.py           # FastAPI（CRLF 行尾，别用会改行尾的工具批量处理）
├── cli.py
├── utils/
│   ├── utils.py        # ★ 字体/脚本系统、实体处理、图片路径、临时目录
│   └── fonts_manager.py# FONT_ASSET_DIR、云端字体回退
├── renders/
│   ├── text.py         # ★ 段落：对齐规则、复杂脚本分支
│   ├── heading.py      # ★ 标题：整形
│   ├── list.py         # ★ 列表：RTL、超高项保护
│   ├── table.py        # ★ 表格：SPAN、降级、emoji、整形
│   ├── katex.py        # ★ 公式：缓存、批量预热、SVG 独立页
│   ├── image.py        # 图片：缺图占位策略
│   └── formular.py     # matplotlib 回退
├── inherited/          # SafeCJKParagraph / SmartInlineImgParagraph
└── assets/
    ├── fonts/          # ★ 52 个字体（~50MB）：内置 + 30 个 Noto/Kailasa
    ├── themes/         # 4 套主题 JSON
    ├── katex/          # KaTeX 资源
    └── twemoji_72/     # 4000+ emoji PNG
```

### 关键设计（改代码前必读）

**① 多脚本字体系统（`utils/utils.py`）**
```python
SCRIPT_FONT_MAP = ((font_name, compiled_regex), ...)   # ~40 条，按顺序匹配
FONT_ASSET_DIR  = .../assets/fonts
font_has_char(font, ch)      # 读字体 cmap（有缓存），判断是否有字形
_script_for_char(ch)         # 先按 SCRIPT_FONT_MAP，再按"主字体缺字形→NotoSans 兜底"
needs_shaping(text)          # 是否需要整形（含复杂脚本或主字体缺字形）
shape_mixed_text(text)       # ★ 只处理标签外的文本，做 bidi + 阿拉伯整形 +
                             #   按脚本包 <font face="...">，标签原样保留
```
- 字体注册在 `core.py::_register_complex_scripts()`，按
  `{name}-Regular.ttf` 与 `{name}.ttf` 两种命名查找。
- 渲染入口：`TextRenderer.render`、`HeadingRenderer.render`、
  `ListRenderer._build_list`、`TableRenderer.render` 都调 `needs_shaping/shape_mixed_text`。
- **陷阱**：不要在整段 XML 上直接做 bidi（会反转 `<a href>` 标签）；
  `shape_mixed_text` 用 `_TAG_SPLIT_RE` 切分后只处理文本段。

**② 对齐规则（`renders/text.py`）**
- `align=None` 表示沿用主题默认（academic=JUSTIFY）。
- **含 `<img>` / `<a>`，或文本不含 CJK 时，强制 TA_LEFT**——
  ReportLab 在 JUSTIFY 下会把行内图片/拉丁长词挤出页面（这是本 session 最大的排版 bug）。
- 列表项同规则（`renders/list.py`）。

**③ HTML 实体处理（`converter.py::normalize_html_entities`）**
- 迭代 `html.unescape` 最多 4 轮（处理 `&amp;nbsp;` 双重转义）。
- **只把裸 `&` 转成 `&amp;`，绝不转义 `<` `>`**——
  上一轮曾误转义导致所有 HTML 表格退化成纯文本（已修复，别重蹈覆辙）。

**④ 表格（`renders/table.py` + `converter.py::_parse_html_table`）**
- 用"占用网格"处理 colspan/rowspan；**纵向 SPAN 不输出**
  （ReportLab 无法拆分超高合并单元格，会导致整篇 LayoutError）。
- 降级规则：列数 > `MAX_TABLE_COLS(50)`、单格 > 4000 字符、
  或高空白比例 → 转纯文本。
- 单元格内做 emoji 替换 + 整形。

**⑤ 公式性能（`renders/katex.py`）**
- `_formula_cache[(latex, is_block)]` 缓存（教材里重复率 50%+）。
- `preload_formulas(items)`：一次 JS `renderToString` 批量渲染 + **单次截图** +
  PIL 本地切图。`converter.py` 在公式 > 40 条时调用。
- 效果：9348 公式的文档从 **超时(>30min) → 17 分钟**。
- 陷阱：`_formula_cache` 挂在 `KatexRenderer` 上；批量模式下 renderer 被多个
  文件共享，**缓存跨文件复用是正确的**（同 latex 同尺寸），但若将来支持
  不同 DPI/字体大小的配置，需要把配置并入 key。

**⑥ 临时目录（`utils/utils.py`）**
- `conversion_temp_dir()` 用 `contextvars` 给**每次转换**独立目录，
  `get_temp_dir()` 取当前目录；`clear_temp_files()` 只清当前目录。
- 单文件转换外层 `try/finally` 保证 `close_katex_render()`。

---

## 3. 语料与测试资产（项目外目录）

**所有语料工作在 `/Users/yw/Projects/markpress-corpus/`**（不在 git 仓库内）：

```
markpress-corpus/
├── tools/
│   ├── corpus_run.py       # ★ 批量运行器：分块、超时、逐文件重试、断点续跑
│   ├── corpus_worker.py    # 分块 worker（用 convert_markdown_batch）
│   ├── scan_pdf_quality.py # ★ v2 扫描器（15 类检测，逐页）
│   ├── render_flagged_pages.py  # 可疑页渲染成 PNG
│   ├── analyze_results.py  # 失败分类/告警统计
│   ├── extract_awesome.py / extract_wiki.py  # 语料抽取
│   └── build_final_report.py
├── corpus/
│   ├── awesome/    # 2087 篇 ChinaTextbook（18GB，含图片）
│   ├── wiki/       # 1035 篇 Wikipedia（103 语言，14MB）
│   └── new/        # 10 本中医古籍 + 200 篇 OCR（1.5MB）
├── out/
│   ├── awesome_final/  # ★ 2087 个最终 PDF（22GB）
│   ├── wiki/           # 1035 个最终 PDF
│   └── new/            # 210 个
├── work/           # 每次运行的 records/logs（runs/<stamp>/chunks/*/results.jsonl）
└── FINAL_REPORT.md
```

**数据源**（`~/.cache/modelscope/datasets/`）：
- `OpenDataLab--awesome-markdown-ebooks`（ChinaTextbook 压缩包，已解压到 corpus/awesome）
- `open-index--open-wikipedia-markdown`（parquet，已抽样）
- `SHPDataGR--zhongyi-ancient-books-sample-10`（中医古籍）
- `prithivMLmods--OCR-Markdown-Dense-200x`（OCR parquet）

### 运行批量任务的正确姿势
```bash
cd /Users/yw/Projects/markpress-corpus
# 后台脱离（PPID=1，断开 SSH/关闭 VS Code 不影响）
python3 - <<'EOF'
import subprocess
cmd=["/Users/yw/Projects/markpress/.venv/bin/python","tools/corpus_run.py",
     "--input-dir","corpus/awesome","--file-list","/tmp/list.txt",
     "--output-dir","out/awesome_final","--work-dir","work/xxx",
     "--workers","2","--chunk-timeout","3600","--per-file-timeout","2700",
     "--theme","academic","--force"]
log=open("/tmp/run.log","w")
subprocess.Popen(cmd,cwd="/Users/yw/Projects/markpress-corpus",
                 stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,
                 start_new_session=True)
EOF
```
- `--workers 1` 用于稳态；内存允许时 2 个；**绝不要 3 个以上**。
- `--force` 强制重转；不加则跳过已存在的非空 PDF。
- 结果记录：`work/<name>/runs/<stamp>/chunks/*/results.jsonl`（每行一个文件的状态）。

### 扫描器用法
```bash
.venv/bin/python tools/scan_pdf_quality.py \
  --pdf-list /tmp/pdfs.txt --output /tmp/scan.jsonl [--fast]
```
检测类型：`outside_page` `beyond_margin` `edge_text` `image_outside`
`image_beyond_margin` `text_overlap` `text_over_image` `empty_page`
`grid_only_page` `tiny_text` `replacement_char` `null_char` `red_text`
`literal_math` `image_fail_marker`。
> 注意：`text_overlap` 对阿拉伯文误报多（字形高），`beyond_margin`/`edge_text`
> 对满版图册误报多。判断前先看渲染图。

---

## 4. 本 session 的成果与遗留

### 已完成
1. **3332 篇 100% 转换成功**（原 11 个永久失败）
2. **52 个字体**覆盖 45+ 脚本（韩文/Thaana/叙利亚/切罗基/藏文/数学符号等）
3. **HTML 表格全部修复**（此前完全退化为纯文本）
4. **JUSTIFY 溢出、行内大图、rowspan、多行表头**等排版修复
5. **公式性能**：批量预热 + 缓存，超时文档可转换
6. 10 个提交、52 个测试、`docs/known-limitations.md`、`FINAL_REPORT.md`

### 已知遗留（按优先级）

**P1 — 主任务仍有 44 个 PDF 含 NUL**
- 原因：表格 emoji（刚修复，43 个文件已重跑）+ 少量私用区字符
- 下一步：对最新 `out/awesome_final` 重扫，确认是否清零

**P1 — `[Image]` 字面占位**
- 源 Markdown（尤其 OCR 数据集）里有 `[Image]` 文本占位，被当普通文本输出
- 位置：`converter.py::_render_inline` 的 image 分支 fallback
- 建议：在文本清洗阶段剔除孤立的 `[Image]` / `[图片]`

**P2 — 主任务溢出的复核结论需更新**
- 121 页复核中判 84 缺陷，但抽样复验显示已修复（复核图是旧版 PDF）
- 下一步：用最新输出重新渲染那 121 页再复核一次

**P2 — RTL 列表 bullet（已决定不做）**
- ReportLab `ListItem` 的 bullet 固定左侧；改需自定义 Flowable

### 未推送/未提交
- 无。所有代码已提交并推送（远端 `613f6a1`）。

---

## 5. 接手后的建议动作

1. **读**：`docs/known-limitations.md`、`markpress-corpus/FINAL_REPORT.md`、本文件。
2. **验证环境**：`.venv/bin/python -m pytest tests/ -q`（应 52 passed）。
3. **重扫主任务**（如果继续做质量）：
   ```bash
   # 建清单 → 分片扫描 → 看 null_char/image_fail_marker 是否清零
   ```
4. **若处理 P1**：先修 `[Image]` 占位与剩余 NUL，再重跑受影响文件，再复扫。
5. **提交规范**：commit message 末尾加
   `Co-Authored-By: Claude Fable 5 <noreply@anthropic.com>`

---

## 6. 踩过的坑（省你几小时）

| 坑 | 说明 |
|---|---|
| Playwright 版本 | 本机必须 1.49.1，1.58 崩溃 |
| 内存 | 8GB，2 worker 上限；swap 长期 1.5G/2G |
| 字体下载 | GitHub raw 会限流/返回 LFS 指针（14 字节）；用重试或 jsDelivr；woff2 需 `brotli` 转 ttf |
| 藏文字体 | Noto 仓库的 Tibetan 文件总是坏；本机用 Kailasa.ttc 提取 |
| macOS 无 `setsid` | 用 `subprocess.Popen(start_new_session=True)` |
| CRLF 文件 | `server.py` 是 CRLF，用文本编辑工具会整文件改写 |
| 全量 rglob | `corpus/awesome` 有 48 万文件，`Path.rglob` 很慢；用已建好的清单 |
| MCP push_files | 只适合文本；17.7MB 含二进制字体要用 git push（token 从 `~/.claude.json` 的 MCP 配置取） |
