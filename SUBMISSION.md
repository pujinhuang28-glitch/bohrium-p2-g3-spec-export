# 规范导出与文件检查 Skill（spec-export-preflight）

## 好任务

**面向的任务**：把「一份技术要求 JSON + 一个提供 `make_figure()` 的 matplotlib 作图脚本」按规范导出成 TIFF、PDF 或 EPS，并对**真正写出的文件**逐项做预检，产出 `preflight.json`（`required` / `measured` / `pass` / `all_pass`）和平台约定的 `result.json`（`case_id` + `output_contract` 全部字段）。对应平台运行方式：`/input/case.json` + `task.md` + 作图材料 → `/app/output`，入口脚本调用约定为 `export_artwork.py 要求.json 作图脚本.py 输出目录`。

**典型输入**：要求 JSON 给出 `file_name`、格式、物理尺寸、DPI、颜色模式（RGB/CMYK/灰度）、压缩方式、字体与字体嵌入、透明度、线宽、文件大小上限；作图脚本返回 Figure，图稿内容由脚本决定。**期望产出**：指定名称与格式的成品文件、逐项实测的 `preflight.json`、满足输出合同的 `result.json`。

**明确不处理**：重新设计或重画图稿、修改科学数据/文字/结论、生图模型调用、需要外部软件（Ghostscript/Illustrator/Photoshop）才能完成的格式转换，以及“验证某外部软件兼容性”的声明。

**为什么值得做**：科研图在软件里预览正常、导出后却出错是高频问题——`bbox_inches="tight"` 悄悄改掉物理尺寸；字体没嵌入导致换机变字；CMYK/灰度没真正转换；EPS 根本没有 alpha 却被写成“已保留透明”；更糟的是报告里写着 `pass: true` 却从未读过成品文件。这个任务把“导出 + 从文件字节实测 + 如实报告”固定成可复跑的流程：所有数字都能对回文件，缺库或格式限制会显式降级并留在报告里，减少了返工，也让“报告是否真实”这件事可被复核。

## 好作品

**入口与分工**：`SKILL.md` 是 Agent 入口，写清触发条件、六步流程、检查项判定规则、格式处理规则、降级矩阵与硬规则；`scripts/export_artwork.py` 是主入口（读要求 → 设置 rcParams 与物理尺寸 → 调用 `make_figure()` → 导出 → 实测 → 写 `preflight.json`/`result.json`）；`scripts/preflight_artwork.py` 对已有成品独立复测；`scripts/artwork_core.py` 承载配置规范化、文件测量、预检构建、`output_contract` 映射与环境探测；`scripts/probe_environment.py` 只读探测可选库/工具/能力；`examples/` 提供字段参考、最小示例与边界记录。`README.md` 说明安装、依赖、接口、输出结构与限制。

**主要步骤与判断规则**：

1. 读取要求 JSON（支持英文/中文键名、`in/mm/cm/pt` 单位、嵌套 `requirements`/`spec` 等容器），规范化出目标格式、物理尺寸、DPI、颜色模式、压缩、字体、透明度、线宽、文件大小上限；`case_id` 与 `output_contract` 可从要求 JSON、`--case-id`/`--case-file` 或同目录/上级/`/input` 的 `case.json` 发现。
2. 探测环境：matplotlib/Pillow/pypdf/numpy/pandas 与 Ghostscript/pdfinfo/pdftoppm 等；缺少依赖不崩溃。
3. 在调用 `make_figure()` **之前**设置 `lines.linewidth`、字体回退链、`pdf.fonttype=42`、`ps.fonttype=42` 与 `savefig.bbox="standard"`；用 `fig.set_size_inches()` 强制物理尺寸，绝不用 `bbox_inches="tight"`；图尺寸被改变且原图没有布局引擎时仅重排页边距（不改物理尺寸）。
4. 导出并按格式处理：TIFF 用 matplotlib 渲染 + Pillow 原子落盘，按需处理 RGB/灰度/CMYK、透明、LZW/DEFLATE/PACKBITS/JPEG/NONE，CMYK 优先走可用 ICC（`PIL.ImageCms`），没有 ICC 时如实声明颜色近似；PDF 矢量输出、TrueType 嵌入、`MediaBox` 等于目标尺寸、按需透明与 Flate/无压缩；EPS 用 Type 42 嵌入 TrueType（不依赖 Ghostscript），无 alpha，灰度/CMYK 需求通过重写 PostScript 颜色算子实现并在报告记录。
5. **独立测量真实文件**：TIFF 用标准库解析 IFD 标签（宽高、Compression、Photometric、ExtraSamples、X/YResolution 等）并用 Pillow 复核像素模式与 alpha 范围；PDF 优先 pypdf，缺失时用原始对象扫描字体、正则读 `MediaBox`、zlib 解压内容流判断颜色算子/背景是否绘制/`/FlateDecode`；EPS 直接解析 PostScript 文本（BoundingBox、颜色算子、字体定义、IncludeResource）。无 pypdf/Pillow 时仍能给出可复核的实测值，`info.methods` 记录所用解析路径。
6. 预检规则：格式按魔数；物理尺寸误差 ≤1%（TIFF 像素/DPI、PDF MediaBox÷72、EPS BoundingBox÷72）；DPI 对纯矢量 PDF/EPS 记 `N/A`（无嵌入位图，页面与分辨率无关），PDF 含嵌入位图时从 `cm ... Do` 放置矩阵与像素尺寸计算有效 DPI（要求 ≥ 要求值，2% 容差），EPS 含位图时无法从文件测得则记 `null`；颜色/压缩/字体嵌入/透明度按各自文件证据判定；EPS 要求透明必然失败；无法测量写 `measured: null, pass: null` 并在 `notes` 说明；渲染期缺字警告会追加 `glyphs` 失败项。`all_pass` 仅当所有检查为 true；`status` 取 `complete`/`partial`/`failed`。
7. `result.json` 把 `output_contract` 的每个字段提升到顶层（`file_path`、`preflight_path`、`preflight`、`status`、`all_pass`、`checks`、`file_size_mb`、`format`、`dpi`、`physical_size`、`color_mode`、`compression`、`font_embedded`、`transparency`、`uncertainty`、`notes`、`summary` 等名称可映射，未识别字段有兜底对象），并用 `contract_fields`/`contract_fill` 记录来源与映射方式。

**复用方式**：换案例只需换要求 JSON 与作图脚本；`export_artwork.py 要求.json 作图脚本.py 输出目录` 即可。要求字段允许常见别名与单位写法，不需要改脚本；可选 `--case-id`、`--case-file` 处理非标准输入布局；`preflight_artwork.py 要求.json 成品文件 --out 报告路径` 可对任何一次导出的成品独立复核。每个脚本都带 `--self-test` 与 `--version`，`--help` 与 `SKILL.md` 中出现的命令/flag 一致。

**设计上的取舍**：不为了让 `all_pass` 变绿而虚报——例如 EPS 不支持透明就记 `transparency: false, pass: false`；TIFF 的 `font_embedded` 明确记为 `N/A (rasterized text)` 而不是编造布尔测量；线宽只记录“已在绘图前按 rcParams 设置”，不声称逐线实测；字体族缺失时记录回退链而不声称使用了请求字体；PDF 不做外部工具转换就如实报告颜色模式不匹配。代价是部分边界案例的 `all_pass` 会是 false，但这正是本题“报告必须真实”的要求。

## 好效果

以下全部是本地实际运行过的验证（Windows 11、Python 3.11.16、matplotlib 3.11.2、Pillow 12.3.0、pypdf 6.19.0；**未在 Linux 或平台评测容器中运行过**）。

**1. 四个脚本自检均退出码 0**

- `artwork_core.py --self-test`：9 项通过、0 跳过、0 失败（英文/中文键名与缺失字段规范化、尺寸单位与嵌套容器、TIFF 原始 IFD 解析 + Pillow 测量 RGB/CMYK/灰度/RGBA 与 LZW/DEFLATE、PDF/EPS 测量含 pypdf 与原始回退、预检通过/失败语义、`output_contract` 映射、环境探测）。
- `export_artwork.py --self-test`：39 项检查通过（TIFF CMYK+LZW、PDF 字体嵌入+透明、EPS 基础、EPS 灰度转换、EPS 透明冲突如实失败、不存在字体被记录到 `uncertainty`、合同字段提升）。
- `preflight_artwork.py --self-test`：18 项通过（EPS 报告、EPS 透明失败、缺失文件失败、TIFF 报告）。
- `probe_environment.py --self-test`：环境探测结构与 JSON 序列化通过。

**2. 三组自造数据、12 次端到端导出（每次独立 subprocess）**

| 数据集 | 覆盖 | 结果 |
|---|---|---|
| 常规 | 3.5×2.625 in；TIFF 300 dpi CMYK LZW（Arial/字体嵌入/1.5 pt 线宽/≤2 MB）；PDF 矢量+字体嵌入+透明；EPS 字体嵌入 | 3/3 `all_pass: true`、`status: complete`；TIFF 实测 `physical_size [3.5, 2.6233]`、`dpi 300`、`CMYK`、`LZW`、`0.2917 MB`；PDF 实测 `[3.5, 2.625]`、`font_embedded true`、`transparency true`、`RGB`、`0.0274 MB`；EPS 实测 `[3.5, 2.625]`、`font_embedded true`、`RGB`、`0.0774 MB` |
| 边界 | 1.0×0.75 in、600 dpi、灰度、DEFLATE；7.2×4.8 in PDF 无压缩；EPS CMYK；TIFF 透明 RGBA + PACKBITS；mm 单位尺寸；EPS 要求透明 | 前 5 个 `all_pass: true`（灰度 TIFF 0.0133 MB；PDF 无压缩 0.0185 MB；EPS CMYK 0.0751 MB；RGBA TIFF `transparency true`、1.0275 MB；mm 尺寸换算为 `[2.0, 1.5]`）；EPS 透明案例 `all_pass: false`、`status: partial`、`transparency required true / measured false / pass false`（0.0263 MB）——预期内的真实失败 |
| 含缺失与中文字段 | 中文键名/值（文件名称、格式、物理尺寸、分辨率、颜色模式、字体、透明度、线宽）、省略压缩/字体嵌入/大小上限、中文标签与 `NaN` 缺失点 | 3/3 `all_pass: true`、`status: complete`；TIFF 灰度 4.0×3.0 in @300 dpi（0.0309 MB）；PDF 仅 4 个要求项也全部通过（0.0208 MB）；EPS 灰度 3.0×2.0 in 通过（0.0307 MB）；未指定要求对应的检查没有出现，中文标签没有产生缺字警告 |

**3. 独立复测**：对 12 次导出逐个运行 `preflight_artwork.py`，逐项比较 `checks` 的 `metric`/`measured`/`pass`，12/12 与导出时的 `preflight.json` 一致（`glyphs` 属渲染期检查，不参与文件复测比较；本轮未出现缺字项），独立复核的 `all_pass` 也一致。

**4. 缺库回退实测**：通过临时目录的导入拦截让 `import pypdf` 失败后复测常规 PDF，文件级检查全部仍通过，`info.methods` 变为原始 `MediaBox`/内容流/字体扫描；让 `import PIL` 失败后复测常规 TIFF，仅凭 TIFF IFD 标签得到同样的格式/DPI/物理尺寸/CMYK/LZW 结论并通过。另通过覆盖本地探测结果模拟缺 Pillow 导出 TIFF，得到 PDF 回退（`fallback_used: true`、`format` 检查 false、`status: partial`）与缺 matplotlib 时 `status: failed`（退出码 1）——这两项是本地模拟，不是平台容器实测。

**5. 失败与边界实测**：非法 JSON、缺失作图脚本均使 `export_artwork.py` 返回 1，并写出 `status: failed` 的 `result.json` 与说明性 `preflight.json`；TIFF 同时要求 CMYK 与透明时保留透明并如实报 `color_mode required CMYK / measured RGB / pass false`（`status: partial`）；文件大小上限 0.05 MB 的 TIFF 导出后实测 0.7727 MB，`file_size_mb pass false`，没有修改 DPI 标签或插值放大；请求不存在的字体时结果通过文件级检查但 `uncertainty` 与 `applied.fonts_missing` 记录回退。另用 `imshow` 热图 PDF 验证内嵌位图的有效 DPI：150 dpi 导出实测 150.0×150.0，要求 300 dpi 时如实 `pass false`；300 dpi 导出实测 300.0×300.0，要求 150/300 dpi 均通过。

**6. 仍未覆盖/仍有限制**

- 没有在平台 Linux 容器中实测字体可用性（如 Arial/Times New Roman 是否存在）、matplotlib/Pillow/pypdf 版本差异或中文容器字体；本 Skill 在缺字体时使用回退链并记录不确定性，但无法保证与本地相同的字体族。
- 没有在 Ghostscript、Illustrator、Photoshop、LibreOffice 等外部软件中做兼容性验证（本机未安装 Ghostscript），本 Skill 也不声称做过。
- PDF 的 CMYK/灰度转换未实现；EPS 含嵌入位图时的有效 DPI 无法从文件测得（记 `null`）；EPS 不支持透明；TIFF 的 CMYK+alpha 无法同时保存；无 ICC 时 CMYK 为直接转换的近似颜色；线宽未逐线复测；未做 OCR 级文字完整性检查。这些边界都会在报告中显式失败或写入 `limitations`/`uncertainty`，不会伪装成通过。
