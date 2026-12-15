# spec-export-preflight — 科研图稿规范导出与文件检查 Skill

版本：1.0.0

把「技术要求 JSON + 提供 `make_figure()` 的 matplotlib 作图脚本」导出为符合规格的 TIFF/PDF/EPS，并对**实际生成的文件字节**逐项测量，产出真实的 `preflight.json` 与 `result.json`。本 Skill 只做导出与检查：不重画图稿、不改科学内容、不做外部格式转换软件兼容性声明。

## 目录结构

```
SKILL.md                          # Agent 入口：触发条件、流程、判定规则、硬规则
SUBMISSION.md                     # 提交说明：好任务 / 好作品 / 好效果
README.md                         # 本文件：安装、接口、输出结构、限制、维护
scripts/
  artwork_core.py                 # 共享库：配置规范化、TIFF/PDF/EPS 测量、预检、合同映射、环境探测
  export_artwork.py               # 主入口：加载作图脚本 → 导出 → 实测 → 写 preflight.json/result.json
  preflight_artwork.py            # 对已有成品文件独立复测，输出预检 JSON
  probe_environment.py            # 探测可选库/工具/能力（只读）
examples/
  requirements_reference.md       # 要求 JSON 全量字段别名、单位、预检/结果字段说明（示例）
  quickstart.md                   # 最小调用示例与实际输出摘录（示例，不是正式案例结果）
  edge_cases.md                   # 边界与失败场景的实际行为记录
```

## 安装与运行环境

- Python 3.8+（本地验证环境为 Python 3.11.16）；核心逻辑只依赖标准库。
- 运行时可选依赖（自动探测，缺失会降级或如实失败）：
  - `matplotlib`：必需，用来执行平台提供的作图脚本；缺失时 `status: failed`。
  - `Pillow`：TIFF 导出/像素级检查需要；缺失时 TIFF 降级为 PDF 回退（`status: partial`）。
  - `pypdf`：可选，优先用于 PDF 解析；缺失时自动改用内置原始字节解析器。
  - `numpy` / `pandas`：本 Skill 自身不需要；若作图脚本使用则由该脚本依赖。
  - 外部工具 `gs`/`pdftoppm`/`pdfinfo`/`fc-list`：仅探测与记录，不作为依赖。
- 不需要网络、不需要 API Key、不写入固定本机路径；运行时输入输出路径均由参数给出（平台约定 `/input`、`/app/output` 除外）。

## 快速开始

平台运行时把 Skill 挂载在 `/skills/weekly-skill`（入口为 `/app/submission/SKILL.md`），输入在 `/input`，产物写到 `/app/output`。

```bash
# 1) 探测环境（可选，推荐）
python /skills/weekly-skill/scripts/probe_environment.py --json

# 2) 导出 + 预检（三个位置参数：要求 JSON、作图脚本、输出目录）
python /skills/weekly-skill/scripts/export_artwork.py /input/requirements.json /input/figure.py /app/output

# 3) 对成品独立复测（可选，推荐）
python /skills/weekly-skill/scripts/preflight_artwork.py /input/requirements.json /app/output/figure1.tif --out /app/output/preflight_recheck.json
```

本地调用时把 `/skills/weekly-skill/scripts` 换成 `scripts`、把 `/app/output` 换成实际输出目录即可。

## 命令行接口

### `export_artwork.py`

```
usage: export_artwork.py [-h] [--case-id CASE_ID] [--case-file CASE_FILE]
                         [--self-test] [--version]
                         [config] [figure_script] [output_dir]
```

| 参数 | 说明 |
|---|---|
| `config` | 技术要求 JSON 路径（也接受平台 `case.json` 类型的结构） |
| `figure_script` | 提供 `make_figure()` 返回 matplotlib `Figure` 的 Python 文件 |
| `output_dir` | 输出目录；写入 `<file_name>`、`preflight.json`、`result.json` |
| `--case-id` | 显式覆盖 `case_id` |
| `--case-file` | 显式指定 `case.json` 路径（用于发现 `case_id` / `output_contract`） |
| `--self-test` | 运行端到端自检（临时目录，自动清理） |
| `--version` | 打印版本 |

退出码：`0` = 目标文件已产出且报告已写入（`all_pass` 可能为 `false`，必须看报告）；`1` = 硬失败（无可用目标文件）；`2` = 命令行用法错误。

### `preflight_artwork.py`

```
usage: preflight_artwork.py [-h] [--out OUT] [--self-test] [--version]
                            [config] [artwork]
```

| 参数 | 说明 |
|---|---|
| `config` | 技术要求 JSON |
| `artwork` | 待测的成品文件（TIFF/PDF/EPS） |
| `--out` | 把预检 JSON 同时写到指定路径 |
| `--self-test` / `--version` | 自检 / 版本 |

行为：向 stdout 打印完整预检 JSON；退出码 `0` = 全部检查通过，`2` = 报告已生成但并非全部通过，`1` = 配置或输出读写错误。该命令只读成品文件；不含导出时的渲染期 `glyphs` 缺字检查。

### `probe_environment.py`

```
usage: probe_environment.py [-h] [--json] [--out OUT] [--self-test]
                            [--version]
```

默认打印人类可读摘要；`--json` 打印 JSON；`--out` 额外写 JSON 文件。只探测、不安装、不修改环境。

### `artwork_core.py`

```
usage: artwork_core.py [-h] [--self-test] [--version]
```

共享库。单独执行时运行内置单元自检。

## 要求 JSON 的读取规则

- 顶层键既可用英文，也可用常见中文键名；大小写、空格、连字符、下划线不敏感。
- 支持把要求嵌套在 `requirements`、`spec`、`specification`、`export`、`figure`、`technical_requirements`、`artwork`、`constraints`、`settings` 等容器对象里；同名顶层键优先。
- 尺寸统一换算为英寸参与判定：`in`/`inch`/`英寸`、`mm`/`毫米`、`cm`/`厘米`、`pt`/`点`；`px` 无法在无 DPI 时换算，会被忽略并给出警告。
- 要求值缺失时，对应检查不出现（不虚构要求）；无法测量的要求写 `measured: null, pass: null` 并写 `notes`。
- 完整的键名别名、取值写法、预检与结果字段说明见 `examples/requirements_reference.md`。

## 导出与测量实现

### 通用步骤

1. 读取要求并规范化；发现 `case_id` / `output_contract`（要求 JSON 顶层 → 同目录/上级/`/input` 的 `case.json` → `--case-id` / `--case-file`）。
2. 探测环境（模块、版本、外部工具、CMYK ICC、能力标记）。
3. 在调用 `make_figure()` **之前**设置 rcParams：`lines.linewidth`、字体族、`pdf.fonttype=42`、`ps.fonttype=42`、`savefig.bbox="standard"`；请求字体不可用时使用可用字体回退链（附 DejaVu Sans 与 CJK 回退）并写入 `uncertainty`。
4. 调用 `make_figure()`，用 `fig.set_size_inches()` 设定目标物理尺寸；若原尺寸不同且没有布局引擎，调用一次 `fig.tight_layout()` 重排页边距（不改变物理尺寸），记录在 `applied.layout`。**不使用** `bbox_inches="tight"`。
5. 按格式保存（见下），再用独立测量函数读取成品字节。
6. 写 `preflight.json`、`result.json`；`result.json` 把所有 `output_contract` 字段提升到顶层，并在 `contract_fields` / `contract_fill` 记录字段与映射方式。

### TIFF

- matplotlib 以目标 DPI 渲染到临时 TIFF，Pillow 载入后处理：RGB、灰度 `L`、CMYK；按需保留 alpha（`RGBA`/`LA`）；按配置选择压缩（`LZW`、`DEFLATE`、`PACKBITS`、`JPEG`、`NONE`）；写入 `dpi` 标签；以临时文件 + `os.replace` 原子落盘（避免 Windows 下覆盖不同像素模式旧文件失败）。
- CMYK：`PIL.ImageCms` 可用且能找到 CMYK ICC（环境变量 `ARTWORK_CMYK_ICC` 或系统 ICC 目录）时做 sRGB→CMYK 色彩管理转换；否则 Pillow 直接 `convert("CMYK")`，并在 `limitations` 注明颜色为近似。
- CMYK + 透明度同时要求时，Pillow 路径无法同时保存 CMYK 与 alpha：保留透明为 `RGBA`，`color_mode` 检查如实失败，`status: partial`，`uncertainty` 说明。
- 测量：标准库解析 TIFF/BigTIFF 第一个 IFD 的宽高、BitsPerSample、Compression、Photometric、SamplesPerPixel、ExtraSamples、X/YResolution、ResolutionUnit；有 Pillow 时再用它解码像素、读实际模式与 alpha 范围并检查非空白。缺 Pillow 时仍能从标签得到格式、尺寸、DPI、颜色模式、压缩与 alpha 通道标志。

### PDF

- matplotlib 矢量导出，`pdf.fonttype=42` 嵌入 TrueType；`pdf.compression=0` 用于要求 `NONE`，其余用 Flate（`DEFLATE`）。物理尺寸由 `MediaBox`（pt ÷ 72）核对。`transparent=True` 用于要求透明（背景透明）。
- 测量：优先 `pypdf` 读页面、`MediaBox`、`/Font` 资源与字体描述符（`/FontFile`/`/FontFile2`/`/FontFile3`，含 Type0 的后代字体），并读取解压后的内容流；无 `pypdf` 时用原始对象扫描字体、正则解析 `MediaBox`、zlib 解压内容流。颜色模式由内容流中的 `/DeviceRGB`、`/DeviceCMYK`、`/DeviceGray` 与 `rg/RG`、`k/K`、`g/G` 算子推断；透明度由页面首个闭合路径后的绘制算子（`f`/`B` = 绘制背景，`n` = 不绘制）判断；压缩由 `/FlateDecode` 是否存在判断。
- matplotlib 的 PDF 后端不做 CMYK/灰度转换；配置要求这些颜色模式时检查会如实失败并写入 `limitations`。

### EPS

- `ps.fonttype=42` 导出，TrueType 字体以 `/FontType 42` + `/sfnts` 直接嵌入（不需要 Ghostscript）；测量 `HiResBoundingBox`（优先）或 `BoundingBox` 的 pt ÷ 72 得到物理尺寸；字体嵌入由 `/FontType`、`/sfnts`、`/CharProcs`、`%%IncludeResource: font`、文本算子判断。
- EPS 无 alpha：配置要求透明时按不透明导出，`transparency` 检查 `measured: false, pass: false`，`status: partial`。
- 配置要求灰度/CMYK 且图中无栅格图像时，按行重写 PostScript 颜色算子（`setrgbcolor`→`setgray`/`setcmykcolor`、`setcmykcolor`→`setgray`、`setgray`→`setcmykcolor`），公式为 BT.601 亮度与直接 RGB→CMYK；记录到 `applied.color_conversion`。含栅格图像时跳过并注明。

## 输出文件说明

### `preflight.json`

```json
{
  "file": "figure1.tif",
  "checks": [
    {"metric": "format", "required": "TIFF", "measured": "TIFF", "pass": true},
    {"metric": "dpi", "required": 300, "measured": 300.0, "pass": true},
    {"metric": "physical_size", "required": [3.5, 2.625], "measured": [3.5, 2.6233], "pass": true}
  ],
  "all_pass": true,
  "notes": ["..."],
  "info": {
    "format": "TIFF", "size_bytes": 305854, "file_size_mb": 0.2917,
    "physical_size_inches": [3.5, 2.6233], "dpi": 300.0,
    "color_mode": "CMYK", "compression": "LZW", "font_embedded": null,
    "transparency": false, "readable": true, "methods": ["..."]
  },
  "applied": {"line_width": 1.5, "dpi": 300, "compression": "tiff_lzw"},
  "required": {"...": "规范化后的要求"},
  "tool": {"name": "artwork-preflight", "version": "1.0.0"},
  "generated_at": "2026-12-15T12:00:00+08:00"
}
```

（以上数值仅为结构示例，示例值来自本地自测运行。）

`checks` 中每项固定含 `metric`、`required`、`measured`、`pass`；必要时有 `note`。`pass` 可能为 `true`、`false` 或 `null`（未测得）。`all_pass` 仅在全部为 `true` 时为 `true`。`info.methods` 记录实测所用的解析路径（原始解析器/Pillow/pypdf 版本等），便于复核。

### `result.json`

固定字段：

| 字段 | 含义 |
|---|---|
| `case_id` | 案例编号（`--case-id` > 要求 JSON > `case.json`） |
| `status` | `complete` / `partial` / `failed` |
| `summary` | 一行摘要（格式、文件、检查通过数、`all_pass`、状态） |
| `file_path` / `requested_file_path` | 实际导出文件相对输出目录的路径 / 请求的 `file_name` |
| `preflight_path` | `preflight.json` |
| `format` | 实测格式 |
| `all_pass` | 与 `preflight.json` 一致 |
| `checks` / `preflight` | 检查列表 / 完整预检对象 |
| `measured` | 实测摘要（格式、字节数、MB、物理尺寸、DPI、颜色、压缩、字体嵌入、透明度、可读） |
| `required` | 规范化后的要求回显 |
| `applied` | 实际应用的设置（字体解析结果、线宽、DPI、压缩、颜色转换、布局、背景等） |
| `environment` | Python、平台、库可用性与版本、工具存在性、能力标记 |
| `uncertainty` | 不确定性/降级/缺失字体等（列表） |
| `notes` / `limitations` | 补充说明 / 方法与格式限制 |
| `fallback_used` | 是否发生目标格式回退（例如缺 Pillow 时 TIFF→PDF） |
| `method` | 流程说明 |
| `contract_source` / `contract_received` / `contract_fields` / `contract_fill` | 输出合同的来源、收到的定义、字段清单与逐字段映射方式 |
| `elapsed_sec` | 运行耗时（秒） |
| 其他 `output_contract` 字段 | 每个字段按名称映射后提升到结果顶层 |

`output_contract` 的字段映射支持：`file_path`/`exported_file`/`artwork_path`/`figure_file` 等 → 导出路径；`preflight_path`/`preflight_file` → `"preflight.json"`；`preflight`/`preflight_report` → 预检对象；`status`、`all_pass`、`checks`、`file_size_mb`、`format`、`dpi`、`physical_size`、`color_mode`、`compression`、`font_embedded`、`transparency`、`uncertainty`、`notes`、`summary`、`method`、`environment`、`applied`、`required`、`line_width` 等；`type` 为 `array`/`object`/`string`/`boolean`/`number`/`integer` 时会做相应类型规整；无法识别的字段名写入包含 `summary` 与 `available_fields` 的兜底对象，并标记 `contract_fill` 为 `fallback`（不会丢弃字段，也不会假装有直接映射）。

## 环境探测结果字段

- `libraries`：`matplotlib`、`PIL`、`pypdf`、`numpy`、`pandas` 的 `available`、`version`、`error`。
- `tools`：`gs`、`gswin64c`、`ps2pdf`、`pdfinfo`、`pdftoppm`、`mutool`、`magick`、`convert`、`fc-list` 的路径（缺失为 `null`）。
- `capabilities`：`tiff_export`、`pdf_export`、`eps_export`、`eps_transparency`（恒为 `false`）、`pdf_transparency`、`font_embedding_pdf`、`font_embedding_eps`、`cmyk_icc_profile`、`ghostscript`。

## 自检与验证

每个脚本的 `--self-test` 只使用系统临时目录并自动清理，不写入 Skill 目录（脚本开头设置 `sys.dont_write_bytecode = True`，不会产生 `__pycache__`）：

```bash
python scripts/artwork_core.py --self-test
python scripts/export_artwork.py --self-test
python scripts/preflight_artwork.py --self-test
python scripts/probe_environment.py --self-test
```

自检覆盖：英文/中文键名与缺失字段的规范化、尺寸单位与嵌套容器、TIFF 原始 IFD 解析与 Pillow 测量（RGB/CMYK/灰度/RGBA、LZW/DEFLATE）、PDF 与 EPS 测量（pypdf 与原始回退）、EPS 灰度转换与透明冲突、预检通过/失败语义、output_contract 字段映射、环境探测、三类格式端到端导出与报告一致性。更具体的本地验证结果见 `SUBMISSION.md` 的“好效果”。

## 已知限制

- 没有在 Linux 容器或平台评测容器中实际运行过；本地验证环境是 Windows 11 + Python 3.11.16 + matplotlib 3.11.2 + Pillow 12.3.0 + pypdf 6.19.0。缺失库的降级路径通过原始解析器自测与覆盖探测结果的本地测试验证，但不同版本/发行版的字体与 matplotlibrc 可能改变视觉细节。
- 未在 Ghostscript、Adobe Illustrator、Photoshop、LibreOffice 等外部软件中做兼容性验证；本 Skill 也不依赖这些软件。
- 线宽只在绘图前通过 rcParams 应用并记录，没有从成品逐条线复测；字体族名称只记录解析结果，不作为 `checks` 条目。
- EPS 无法表达 alpha；PDF 后端不做 CMYK/灰度转换；Pillow TIFF 路径无法同时保存 CMYK 与 alpha。这些情况都会在报告中如实失败并注明，而不是假装通过。
- 颜色模式对 PDF/EPS 是从内容算子推断的，不等价于完整的色彩管理/预检工具；TIFF CMYK 未找到 ICC 时是直接转换，可能产生色偏。
- 没有做 OCR 级别的文字完整性检查；文字完整性由 matplotlib 渲染过程与缺字警告、文件可读性检查共同覆盖。物理尺寸与排版由作图脚本的图稿内容决定。
- `file_size_mb` 的 1 MB 按 1048576 字节计算；`physical_size` 判定容差为每维 1%。
- 图像中的位图（例如 `imshow`）按 matplotlib 的 DPI 设置栅格化；PDF 含嵌入位图时从内容流 `cm ... Do` 放置矩阵与像素尺寸实测有效 DPI（要求是下限，2% 容差）；EPS 含位图时无法从文件测得，`dpi` 检查记 `measured: null`，不猜测。

## 维护说明

- 修改脚本后依次运行四个 `--self-test`，确认退出码为 0；再跑 `export_artwork.py` 的端到端案例与 `preflight_artwork.py` 的独立复核。
- 要求字段/别名的扩展集中在 `scripts/artwork_core.py` 的 `ALIASES` 与解析函数；格式测量入口为 `measure_file()`；预检规则集中在 `build_preflight()`；合同映射集中在 `_contract_value()` / `fill_output_contract()`。
- 不要在脚本或文档中写入令牌、账号、密码或本机固定路径；不要删除失败检查或把无法测量的项改成通过。
