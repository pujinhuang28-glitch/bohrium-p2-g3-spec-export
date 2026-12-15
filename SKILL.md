---
name: spec-export-preflight
description: "科研图稿规范导出与文件检查 Skill：当任务给出技术要求 JSON（file_name、格式 TIFF/PDF/EPS、物理尺寸、dpi、颜色模式、压缩方式、字体、透明度、线宽、文件大小上限）和提供 make_figure() 的 matplotlib 作图脚本，要求按规范导出图稿、逐项实测实际生成文件并产出 preflight.json 与 result.json 时使用；也适用于平台运行约定（/input/case.json + /input/task.md → /app/output）、调用 export_artwork.py、检查字体是否嵌入、透明度是否保留、CMYK/灰度转换、DPI/物理尺寸/文件大小是否合规、预检报告是否真实准确等场景。只要任务涉及“科研图导出 + 成品文件检查”，就用本 Skill。"
---

# 规范导出与文件检查（spec-export-preflight）

把「技术要求 JSON + 提供 `make_figure()` 的作图脚本」变成：**按配置导出的 TIFF/PDF/EPS 成品** + **基于真实文件字节实测的 `preflight.json`** + **满足 output_contract 的 `result.json`**。本 Skill 只负责导出与检查，不重新设计图稿、不做科学数据分析。

## 何时使用

- 平台/任务给出 `/input/case.json`、`/input/task.md` 以及作图脚本，要求导出图稿与预检报告（平台运行时调用格式：`export_artwork.py 要求.json 作图脚本.py 输出目录`）。
- 用户要求把 matplotlib 图按指定 **物理尺寸 / DPI / 颜色模式 / 压缩方式 / 字体嵌入 / 透明度 / 线宽 / 文件大小上限** 导出为 **TIFF、PDF 或 EPS**，并核对成品是否真的符合要求。
- 用户需要 `preflight.json`（`required` / `measured` / `pass` / `all_pass`）或平台约定的 `result.json`。
- 不适用：没有作图脚本、需要重新画图/改数据/改科学结论的任务；需要生图模型或图像编辑的任务；要求验证某个外部软件（Photoshop、Illustrator、Ghostscript 等）兼容性的任务。

## 输入与输出

| 输入 | 说明 |
|---|---|
| 技术要求 JSON | 读取 `file_name`、格式、物理尺寸、dpi、颜色模式、压缩方式、字体、透明度、线宽、文件大小上限；常见英文/中文键名、尺寸单位（in/mm/cm/pt）与嵌套容器（`requirements`、`spec` 等）都能识别 |
| 作图脚本 | Python 文件，定义 `make_figure()` 并返回 matplotlib `Figure`；图稿内容由它决定 |
| 输出目录 | 写出导出文件（名称严格等于 `file_name`）、`preflight.json`、`result.json` |

| 产物 | 内容 |
|---|---|
| `<file_name>` | 按配置编码的 TIFF/PDF/EPS 成品 |
| `preflight.json` | `file`、`checks`（每项 `metric` / `required` / `measured` / `pass`）、`all_pass`、`notes`、`info`、`applied` |
| `result.json` | `case_id`、`status`、`file_path`、`preflight_path`、`all_pass`、`checks`、`measured`、`uncertainty`、`limitations`、`applied`、`environment`，以及 `output_contract` 的全部字段（映射方式记在 `contract_fields` / `contract_fill`） |

## 标准流程

### 第 1 步：读输入，找齐三样东西

1. 读 `/input/task.md` 与 `/input/case.json`，确认 `case_id`、`output_contract` 以及本题实际的材料文件名；再用目录列表确认技术要求 JSON 与作图脚本的真实路径。
2. 确认作图脚本定义了 `make_figure()`；**不要**自己生成或替换图稿。
3. 输出目录按任务要求（平台约定为 `/app/output`）；若目录不存在，脚本会自动创建。

`case_id` 与 `output_contract` 的来源顺序：`--case-id` / `--case-file` 显式指定 → 技术要求 JSON 顶层 → 同目录（或 `/input`）的 `case.json`；脚本会自动发现，不需要手抄字段。

### 第 2 步：探测环境（可选但推荐）

```bash
python /skills/weekly-skill/scripts/probe_environment.py --json
```

关注 `libraries` 与 `capabilities`：

- `matplotlib` 缺失：无法执行 `make_figure()`，导出会如实失败（`status: failed`）；不要编造图件或检查结果。
- `PIL`（Pillow）缺失：仍可导出 PDF/EPS；TIFF 会降级为 PDF 并如实报告格式不匹配（`status: partial`）。
- `pypdf` 缺失：PDF 由内置原始字节解析器测量 `MediaBox`、字体嵌入、颜色算子、透明度与压缩，报告 `info.methods` 会记录所用方法。
- `Ghostscript` 缺失：本 Skill **不依赖** Ghostscript 做 EPS 字体嵌入（`ps.fonttype=42` 直接嵌入 TrueType）；也不会声称在 Ghostscript/Adobe 软件里验证过。

### 第 3 步：执行导出

```bash
python /skills/weekly-skill/scripts/export_artwork.py /input/requirements.json /input/figure.py /app/output
```

- 三个位置参数依次是：**技术要求 JSON、作图脚本、输出目录**。把示例文件名替换为第 1 步确认的真实路径。
- 如 `case_id` / `output_contract` 不在自动发现的位置，可加 `--case-id CASE_ID` 或 `--case-file CASE_PATH`。
- 脚本内部完成：按 `line_width`、`font`、`pdf.fonttype=42`、`ps.fonttype=42` 设置 rcParams → 调用 `make_figure()` → 用 `fig.set_size_inches()` 强制物理尺寸（**不使用** `bbox_inches="tight"`）→ 按要求保存 → 重新读取成品文件逐项实测 → 写出 `preflight.json` 与 `result.json`。
- 退出码：`0` 表示目标文件已产出且报告已写入（**仍需看 `all_pass`**）；`1` 表示硬失败（没有可用目标文件）；`2` 是命令行用法错误。

### 第 4 步：读报告并判断下一步

先读 `preflight.json` 的 `all_pass` 与 `checks`，再读 `result.json` 的 `status`、`uncertainty` 与 `limitations`。

- `all_pass: true` 且 `status: complete`：全部要求项已有实测通过，结束。
- `all_pass: false` / `status: partial`：逐项看 `pass: false` 或 `pass: null` 的指标。
  - 属于格式物理限制的（典型：EPS 要求 `transparency: true`）：保留真实失败结果，在最终答复里说明限制；**不能**手改 `preflight.json` 把 `pass` 改成 `true`。
  - 属于环境缺库/字体不可用的：`uncertainty` 会写明；能通过安装环境修复的由环境侧决定，不能修复就如实报告。
  - 属于文件大小上限、压缩方式、颜色模式等真实不达标的：保留实测值；不要通过改 DPI 标签或插值放大等方式制造“通过”。
- `status: failed`：`result.json` 的 `uncertainty`、`summary`、`notes` 记录了原因（配置不可读、作图脚本不存在、`make_figure()` 报错、matplotlib 缺失等）。向用户报告失败原因，不要伪造产物。

### 第 5 步：独立复核（推荐）

```bash
python /skills/weekly-skill/scripts/preflight_artwork.py /input/requirements.json /app/output/figure1.tif --out /app/output/preflight_recheck.json
```

该命令**只读真实成品文件**重新测量，输出同结构的 JSON；退出码 `0` = 全部检查通过，`2` = 报告已生成但并非全部通过，`1` = 配置/输出读写错误。它不包含导出时的 `glyphs` 检查（该检查来自渲染期缺字警告，无法从成品字节单独测得）。文件级实测项应与导出时的 `preflight.json` 一致。

### 第 6 步：向用户汇报

用简洁清单报告：导出文件（相对输出目录的路径）、格式、实测物理尺寸 / DPI / 颜色模式 / 压缩 / 字体嵌入 / 透明度 / 文件大小、`all_pass` 与 `status`；若有失败项，逐项列出 `required` 与 `measured`（例如“EPS 不支持透明度，`measured=false`、`pass=false`”）；并转述 `uncertainty` / `limitations` 中的实际限制。不要转述未发生的检查。

## 检查项与判定规则

| `metric` | `required` 来源 | `measured` 怎么量 | 通过规则 |
|---|---|---|---|
| `format` | 配置的 `format`（或 `file_name` 扩展名） | 文件头魔数：TIFF `II*\0`/`MM\0*`、PDF `%PDF-`、EPS `%!PS...EPSF` | 与要求格式一致 |
| `dpi` | 配置 `dpi` | TIFF：IFD 的 X/YResolution 与 ResolutionUnit（Pillow 复核）；PDF/EPS：矢量页面不适用；PDF 含嵌入位图时从 `cm ... /名称 Do` 放置矩阵与像素尺寸计算有效 DPI；EPS 含位图时无法从文件测得 | TIFF：与要求误差 ≤ max(0.5, 0.5%)；PDF/EPS 且无位图：记 `N/A (vector; no embedded raster images)` 并通过；PDF 含位图：要求全部嵌入位图有效 DPI ≥ 要求值（2% 容差）；EPS 含位图：`measured=null`/`pass=null` |
| `physical_size` | 配置物理尺寸（统一换算为英寸） | TIFF：像素 ÷ DPI；PDF：`MediaBox` pt ÷ 72；EPS：`HiResBoundingBox`/`BoundingBox` pt ÷ 72 | 每个维度相对误差 ≤ 1% |
| `color_mode` | 配置 `RGB` / `CMYK` / `GRAYSCALE` | TIFF：TIFF 标签与 Pillow 模式；PDF/EPS：从颜色算子与 `/DeviceRGB`、`/DeviceCMYK`、`/DeviceGray` 推断 | 相等；PDF/EPS 若只有灰度算子而要求 RGB，按兼容通过并注明 |
| `compression` | 配置压缩方式（规范化为 `NONE`/`LZW`/`DEFLATE`/`PACKBITS`/`JPEG`/`CCITT`） | TIFF：Compression 标签（1/5/8/32773 等）；PDF：是否使用 `/FlateDecode`（`DEFLATE`，无则 `NONE`）；EPS：恒为 `NONE` | 相等；EPS 只在要求 `NONE` 时通过 |
| `file_size_mb` | 配置上限 | `os.path.getsize()` ÷ 1048576（1 MB = 1048576 字节） | 实测值 ≤ 上限 |
| `font_embedded` | 配置 `font_embedded: true` | PDF：字体描述符含 `/FontFile`/`/FontFile2`/`/FontFile3`（pypdf 或原始对象解析）；EPS：`/FontType 42`+/sfnts（TrueType 嵌入）或 Type 3 `/CharProcs`，`%%IncludeResource: font` 视为未嵌入；TIFF：栅格格式无字体对象 | PDF/EPS：全部字体嵌入（无文本时按适用性通过并注明）；TIFF：记 `N/A (rasterized text)` 并通过 |
| `transparency` | 配置 `transparency` | TIFF：alpha 通道存在且 alpha 最小值 < 255；PDF：解析页面内容流判断背景矩形是填充（不透明）还是 `n` 不绘制（透明）；EPS：格式无 alpha，恒为 `false` | 与要求一致；EPS 要求 `true` 必然失败并写明原因 |
| `readable` | 固定 `true` | 文件头/结构可解析、可打开、TIFF 可解码或标签可读；PDF 检查 `%%EOF`、页面与 `MediaBox`；EPS 检查头与 BoundingBox | `true` |
| `glyphs` | 固定“no missing-glyph warnings” | 仅当渲染过程中 matplotlib 报缺字警告时追加 | 有缺字警告即 `false`（提醒文字可能变成方框） |

说明：

- **线宽**通过 `rcParams["lines.linewidth"]` 在绘图前设置，并在 `preflight.json.applied`、`notes` 与 `result.json.applied` 中记录；**不声称**从成品逐线复测线宽，因此 `checks` 中没有线宽条目。
- **字体族**同样记录在 `applied`（请求字体/实际解析字体/缺失字体）；要求字体不可用时 `uncertainty` 会写明，并自动追加 DejaVu Sans 与可用的 CJK 字体作为缺字回退。字体族名称不单独作为 `checks` 条目。
- **透明度**对 TIFF 以实际 alpha 像素范围为准；对 PDF 以背景是否绘制为准（图例等元素的半透明不算整体透明）；对 EPS 恒为不支持。
- 无法测量的项目写 `measured: null`、`pass: null` 并在 `notes` 说明原因；**不编造通过**。
- `all_pass` = 所有 `checks` 的 `pass` 均为 `true`（包括 `readable`）。`status`：`complete`（目标文件产出且所有检查通过）、`partial`（已产出但有检查未通过/未测或发生降级）、`failed`（没有目标文件）。

## 颜色、字体与格式处理规则

- **TIFF**：用 matplotlib 以目标 DPI 渲染，再用 Pillow 后处理为 RGB / 灰度 L / CMYK，按配置选择 `LZW`（`tiff_lzw`）、`DEFLATE`（`tiff_deflate`）、`PACKBITS`、`JPEG` 或 `NONE`（`raw`）；透明时保存 `RGBA`（灰度用 `LA`）。CMYK 优先用可用的 CMYK ICC（`PIL.ImageCms`）做色彩管理，找不到时用 Pillow `convert("CMYK")` 并在 `limitations` 声明颜色近似。`CMYK` + 透明同时要求时，Pillow 路径无法同时满足：保留透明（RGBA），`color_mode` 如实判失败，`status=partial`。
- **PDF**：矢量优先，`pdf.fonttype=42` 嵌入 TrueType 字体；`MediaBox` 严格等于物理尺寸（英寸 × 72 pt）；`pdf.compression=0` 对应要求 `NONE`，否则 Flate（`DEFLATE`）。matplotlib 后端不做 CMYK/灰度 PDF 转换：若配置要求而文件仍是 RGB，检查如实失败并在 `limitations` 说明（不声称用 Ghostscript 转换过）。透明度通过 `transparent=True` 导出，从内容流验证是否绘制背景。
- **EPS**：`ps.fonttype=42` 直接嵌入 TrueType（不依赖 Ghostscript）；按 `HiResBoundingBox` 校验尺寸；EPS 无 alpha，要求透明时按不透明导出并如实报失败。要求灰度/CMYK 且图中不含栅格图像时，按标准公式重写 PostScript 颜色算子（`setrgbcolor`/`setcmykcolor`/`setgray`），并在 `applied.color_conversion` 记录；含栅格图像时跳过转换并注明。
- **物理尺寸**：严格用 `fig.set_size_inches()` 设定，不使用 `bbox_inches="tight"`；若原图没有布局引擎且尺寸被改变，会调用一次 `fig.tight_layout()` 重排页边距（不改变物理尺寸），结果记录在 `applied.layout`。
- **不修改图稿内容**：不重画、不替换数据、不修改文字；只做导出相关的尺寸、字体、线宽、透明度、颜色模式与压缩处理。

## 要求 JSON 字段（摘要）

完整别名与单位见 `examples/requirements_reference.md`。核心规范化字段：

| 规范字段 | 常见键名示例 |
|---|---|
| `file_name` | `file_name`、`filename`、`output_file`、`文件名`、`输出文件名` |
| `format` | `format`、`file_format`、`格式`；也可省略，由 `file_name` 扩展名推断 |
| `physical_size` | `physical_size`、`figsize`、`size`、`physical_size_inches`、`物理尺寸`；可为 `[宽, 高]`、`{width, height, unit}` 或 `"3.5 x 2.625 in"`；配套 `unit` / `size_unit` 支持 `in`/`mm`/`cm`/`pt` |
| `dpi` | `dpi`、`resolution`、`resolution_dpi`、`分辨率` |
| `color_mode` | `color_mode`、`color_space`、`颜色模式`、`色彩空间`；值支持 `RGB`/`CMYK`/`grayscale`/`灰度`/`RGBA` 等 |
| `compression` | `compression`、`tiff_compression`、`压缩方式`；值支持 `LZW`/`DEFLATE`/`ZIP`/`NONE`/`PACKBITS` 等 |
| `font` | `font`、`font_family`、`字体`；可用逗号分隔多个字体，中文字体名会映射到常见字体名 |
| `font_embedded` | `font_embedded`、`embed_fonts`、`字体嵌入` |
| `transparency` | `transparency`、`transparent`、`透明度`、`透明` |
| `line_width` | `line_width`、`linewidth`、`线宽` |
| `max_file_size_mb` | `max_file_size_mb`、`file_size_limit_mb`、`max_file_size`（可带 `KB`/`MB` 单位）、`文件大小上限` |
| `case_id` / `output_contract` | 顶层或 `case.json`；也支持 `--case-id` / `--case-file` |

顶层可以嵌套在 `requirements`、`spec`、`export`、`figure`、`technical_requirements` 等对象里；同名顶层字段优先。

## 降级与限制

| 情况 | 行为 |
|---|---|
| 缺 matplotlib | 不执行图稿脚本，写 `status: failed` 的 `result.json` 与说明；退出码 1 |
| 缺 Pillow，目标 TIFF | 降级导出 `<同名>.pdf` 作为回退，`preflight` 的 `format` 检查如实失败，`status: partial` |
| 缺 pypdf | 用原始 PDF 对象/流解析（`MediaBox`、字体、颜色算子、透明度、压缩）；`info.methods` 记录方法 |
| 缺 Ghostscript / pdfinfo / pdftoppm | 不依赖它们；本 Skill 不声称做过外部软件兼容性验证 |
| 缺 CMYK ICC | Pillow 直接 `convert("CMYK")`，`limitations` 写明颜色为近似 |
| 请求字体不可用 | 使用可用字体回退链，`uncertainty` 写明缺失字体 |
| EPS 要求透明 | 实际导出不透明，`transparency` 检查失败，`status: partial` |
| TIFF 同时要求 CMYK 与透明 | 保留透明（RGBA），`color_mode` 检查失败，`status: partial` |
| PDF 要求灰度/CMYK | 不做外部转换，颜色检查如实失败，`limitations` 写明 |
| 文件大小超过上限 | 如实 `pass: false`，不通过改 DPI 标签/插值放大来“达标” |
| 渲染期缺字警告 | 追加 `glyphs` 检查（`pass: false`）并写入 `uncertainty`，提醒文字可能缺字 |

## 硬规则（必须遵守）

1. **所有 `measured` 必须来自对真实成品文件的读取**；无法测量的写 `null`，`pass` 写 `null` 并说明。
2. **不得**手工修改 `preflight.json` / `result.json` 把失败改成通过；不得删掉失败检查。
3. **不得**用预制图、示意图或记忆中的图冒充 `make_figure()` 的输出。
4. **不得**用修改文件头 DPI 标签、插值放大、重采样伪造“恢复原生高分辨率”；物理尺寸与分辨率必须按配置真实渲染。
5. **不得**使用 `bbox_inches="tight"` 改变物理尺寸（本 Skill 已在代码中固定为非 tight）。
6. **不得**声称在未实际运行过的外部软件中验证过兼容性（例如“已用 Ghostscript/Illustrator 验证”）。
7. **不得**在提交文件或日志里写入账号、密码、令牌或 API Key。
8. Skill 不依赖网络、外部 API、本机固定路径；所有输入/输出路径由运行时参数给出（平台约定路径 `/input`、`/app/output` 除外）。

## 脚本清单

| 脚本 | 作用 | 调用 |
|---|---|---|
| `scripts/export_artwork.py` | 主入口：读要求、调用 `make_figure()`、导出、实测、写 `preflight.json` 与 `result.json` | `export_artwork.py 要求.json 作图脚本.py 输出目录`；可选 `--case-id`、`--case-file` |
| `scripts/preflight_artwork.py` | 对已有成品文件独立复测并输出预检 JSON | `preflight_artwork.py 要求.json 成品文件 --out 报告路径` |
| `scripts/probe_environment.py` | 探测可选库/工具/能力，不安装、不修改环境 | `probe_environment.py --json`（可加 `--out 环境JSON路径`） |
| `scripts/artwork_core.py` | 共享库：配置规范化、文件测量、预检构建、output_contract 映射、环境探测 | 由其他脚本导入；也可单独运行 `--self-test` |

每个脚本都支持 `--help`、`--self-test`、`--version`。自检命令：

```bash
python /skills/weekly-skill/scripts/artwork_core.py --self-test
python /skills/weekly-skill/scripts/export_artwork.py --self-test
python /skills/weekly-skill/scripts/preflight_artwork.py --self-test
python /skills/weekly-skill/scripts/probe_environment.py --self-test
```

自检只在系统临时目录生成测试文件并自动清理，不会在 Skill 目录写入缓存（脚本开头已设置 `sys.dont_write_bytecode = True`）。

## 参考文档

- `README.md`：安装、依赖、完整接口、输出结构、限制、维护说明。
- `examples/requirements_reference.md`：要求 JSON 全量别名、单位、`preflight.json` 与 `result.json` 字段说明（示例值均为示例）。
- `examples/quickstart.md`：最小调用示例与实际输出摘录（标注示例，不是正式案例结果）。
- `examples/edge_cases.md`：边界与失败场景的实际行为记录（EPS 透明、CMYK+透明、缺库、字号/字体回退等）。
