# 边界与失败场景的实际行为记录（示例）

> 本文件记录**本地自造样例**的实际运行结果（Windows 11、Python 3.11.16、matplotlib 3.11.2、Pillow 12.3.0、pypdf 6.19.0），用于说明边界行为；均为示例，不是正式案例结果。所有数值来自真实运行的 `preflight.json` / `result.json`；字体可用性、文件大小等会随环境变化。

## 1. EPS + 要求透明（格式物理限制）

配置（示例）：

```json
{"case_id": "selftest-boundary-eps-transparency",
 "file_name": "b5.eps", "format": "EPS",
 "physical_size": [2.0, 1.5], "color_mode": "RGB",
 "transparency": true, "max_file_size_mb": 1}
```

实际结果（文件仍正常导出）：

| 检查项 | required | measured | pass |
|---|---|---|---|
| `format` | EPS | EPS | true |
| `physical_size` | [2.0, 1.5] | [2.0, 1.5] | true |
| `color_mode` | RGB | RGB | true |
| `file_size_mb` | <=1 | 0.0263 | true |
| `transparency` | true | false | **false** |
| `readable` | true | true | true |

`all_pass: false`、`status: partial`；`uncertainty` 写明 “EPS/PostScript has no alpha channel; the figure was exported opaque. The transparency preflight check reports measured=false”。**不会**把 EPS 说成支持透明，也不会为了通过而把 `pass` 改成 true。

## 2. TIFF：灰度 600 dpi + DEFLATE + 1.0 × 0.75 in

配置（示例）：`format: TIFF`、`physical_size: [1.0, 0.75]`、`dpi: 600`、`color_mode: grayscale`、`compression: DEFLATE`、`font_embedded: true`、`transparency: false`、`max_file_size_mb: 2`。

实际结果：全部检查通过（`all_pass: true`、`status: complete`）；实测 `dpi: 600.0`、`physical_size: [1.0, 0.75]`、`color_mode: GRAYSCALE`、`compression: DEFLATE`、`file_size_mb: 0.0133`；`font_embedded` 记 `N/A (rasterized text)` 并通过（TIFF 存的是像素，没有字体对象）。

## 3. TIFF：透明背景 + PACKBITS

配置（示例）：`format: TIFF`、`physical_size: [2.0, 1.5]`、`dpi: 300`、`color_mode: RGB`、`compression: PACKBITS`、`transparency: true`、`max_file_size_mb: 2`。

实际结果：`all_pass: true`、`status: complete`；文件为带 alpha 的 TIFF，`transparency` 的 `measured: true`（Pillow 检查 alpha 最小值 < 255）；`compression` 实测 `PACKBITS`；文件大小 1.0275 MB。注意 PACKBITS 在这个图上的体积明显大于 LZW。

## 4. PDF：矢量 + 字体嵌入 + 透明背景 + 无压缩

配置（示例）：`format: PDF`、`physical_size: [7.2, 4.8]`、`dpi: 300`、`color_mode: RGB`、`compression: NONE`、`font_embedded: true`、`transparency: false`。

实际结果：全部通过（`all_pass: true`）；`physical_size: [7.2, 4.8]`（`MediaBox` 518.4 × 345.6 pt ÷ 72）、`color_mode: RGB`、`compression: NONE`（`/FlateDecode` 计数为 0）、`font_embedded: true`（字体描述符含 `/FontFile2`）、`transparency: false`。`dpi` 项记 `N/A (vector; no embedded raster images)` 并通过并附 `note`：页面为矢量、没有嵌入位图，不存在可测的栅格 DPI。

另一组示例把 `transparency` 设为 `true`：PDF 背景不绘制（内容流首个背景路径以 `n` 结束），`measured: true` 通过；普通不透明 PDF 的背景路径以 `f` 结束，`measured: false`。

## 5. EPS：颜色模式转换与尺寸

- 配置 `color_mode: CMYK`、`physical_size: [2.25, 1.5]`、`font_embedded: true`、`transparency: false`：实际 `all_pass: true`；`color_mode: CMYK`，`font_embedded: true`，尺寸 `[2.25, 1.5]`，文件大小 0.0751 MB。导出后 EPS 内的 `setrgbcolor` 全部被改写为 `setcmykcolor`，字体以 `/FontType 42` + `/sfnts` 嵌入。
- 配置 `color_mode: GRAYSCALE`（中文标签图）：实际 `all_pass: true`；`color_mode: GRAYSCALE`，颜色算子只剩 `setgray`，字体以 Type 42 嵌入。
- EPS 的 `dpi` 要求会记 `N/A (vector; no embedded raster images)`（若 EPS 中没有栅格图像）；有栅格图像时该项为 `measured: null, pass: null`。
- EPS 的 `compression` 恒为 `NONE`；如果配置要求 `LZW` 等，该项会如实失败。

## 6. 单位换算：mm 写法

配置（示例）：`physical_size: {"width": 50.8, "height": 38.1, "unit": "mm"}`、`dpi: 300`、`format: TIFF`。

实际结果：`physical_size` 实测 `[2.0, 1.5]`，与要求（换算为英寸）一致并通过；`all_pass: true`。其它已测写法包括 `physical_size: [10, 5], unit: cm`、`width_mm`/`height_mm` 与 `"3.5 x 2.625 in"` 字符串。

## 7. 中文字段、缺失字段与缺失数据点

示例配置（中文键、省略了压缩/字体嵌入/文件大小上限）：

```json
{"案例编号": "selftest-missing-zh-tiff",
 "文件名": "中文图.tif", "格式": "TIFF",
 "物理尺寸": {"width": 4.0, "height": 3.0, "unit": "inch"},
 "分辨率": "300 dpi", "颜色模式": "灰度",
 "字体": "微软雅黑", "透明度": "否", "线宽": 1.0}
```

作图脚本在数据中放了一个 `NaN`（模拟缺失测量点），并使用中文标签（时间、温度、处理组）。实际结果：`all_pass: true`、`status: complete`；`dpi: 300.0`、`physical_size: [4.0, 3.0]`、`color_mode: GRAYSCALE`、`transparency: false`；由于未给压缩/字体嵌入/大小上限，对应检查不出现（没有虚构要求）；中文标签正常渲染（未产生缺字警告）。

另外两份只给最少字段的配置也通过：PDF 只给 `文件名`、`格式`、`物理尺寸`、`透明度`（检查只剩 format/physical_size/transparency/readable）；EPS 只给 `文件名`、`格式`、`物理尺寸`、`颜色模式: 灰度`、`字体: 宋体`、`透明度: 否`。

## 8. TIFF 同时要求 CMYK 与透明（能力边界）

配置（示例）：`format: TIFF`、`color_mode: CMYK`、`transparency: true`、`compression: LZW`、`physical_size: [2.0, 1.5]`、`dpi: 300`。

实际结果：文件被保存为带 alpha 的 RGBA 以保留透明度；`color_mode` 实测 `RGB`、`required: CMYK`、`pass: false`；`transparency` 实测 `true`、通过；`all_pass: false`、`status: partial`；`uncertainty` 写明 Pillow TIFF 路径无法同时保存 CMYK 与 alpha。`preflight.json` 如实记录这个不匹配，不声称通过。

## 9. 文件大小上限不满足

配置（示例）：`format: TIFF`、`compression: NONE`、`physical_size: [2.0, 1.5]`、`dpi: 300`、`max_file_size_mb: 0.05`。

实际结果：文件正常导出，`file_size_mb` 实测 `0.7727`、`required: "<=0.05"`、`pass: false`；`all_pass: false`、`status: partial`。没有通过改 DPI 标签或插值放大来“达标”。（测试时还发现并修复了 Windows 上 Pillow 覆盖旧 TIFF 时像素模式变化导致 `OSError` 的问题；现在 TIFF 先写临时文件再 `os.replace`，因此相同路径重跑也稳定。）

## 10. 请求字体不可用

配置（示例）：`font: "NoSuchFontForSelfTest"`、`format: PDF`、`font_embedded: true`。运行环境找不到该字体时，结果 `status` 仍为 `complete`（文件格式、尺寸、字体嵌入等文件级检查通过），但 `result.json.uncertainty` 明确写入 “requested font(s) not available in this environment: NoSuchFontForSelfTest; matplotlib fell back to the remaining/default font chain”，`applied.fonts_missing` 也记录缺失字体，`applied.font_family_chain` 记录实际使用的回退链。**不会**声称使用了该字体。

中文标签在没有显式指定中文字体时，会自动把可用的 CJK 字体追加到 `font.family` 回退链（本机为 Microsoft YaHei），避免出现缺字方框；若渲染过程中 matplotlib 仍报告缺字，`preflight` 会追加 `glyphs` 检查（`pass: false`）并把警告写入 `uncertainty`。

## 11. 缺库降级（已实测的路径）

- **缺 pypdf**：通过临时目录中的导入拦截让 `import pypdf` 抛 `ImportError`，再用 `preflight_artwork.py` 复测常规 PDF。结果与有 pypdf 时一致：`format`、`physical_size`、`color_mode`、`font_embedded`、`transparency`、`compression` 全部通过；`info.methods` 变为 `raw PDF MediaBox regex` / `raw PDF stream parser` / `raw PDF font scan`，`notes` 记录 “pypdf not available: PDF parsed by raw object/stream fallback”。
- **缺 Pillow**：用同样的导入拦截复测常规 TIFF，仅靠 TIFF IFD 标签得到 `format`、`dpi`、`physical_size`、`color_mode`、`compression`、`transparency=false`，全部通过；`info.methods` 只有 `raw TIFF IFD parser (stdlib)`，`notes` 说明无法做像素级 alpha 范围/非空白检查。
- **模拟缺 Pillow 时导出 TIFF**：通过覆盖本地环境探测结果模拟（非真实缺库容器）。`export_artwork.py` 仍产出回退 PDF（`file_path: figure1.pdf`），`preflight` 的 `format` 检查为 `required: TIFF, measured: PDF, pass: false`，`all_pass: false`、`status: partial`、`fallback_used: true`，`uncertainty` 说明 Pillow 缺失导致 TIFF 未产出。这是本地模拟测试，不是平台容器实测。
- **模拟缺 matplotlib**：通过覆盖本地环境探测结果模拟。`export_artwork.py` 写出 `status: failed` 的 `result.json`（含 `case_id`、`uncertainty`、`summary`）与说明性 `preflight.json`，退出码 1，不编造图件。
- **无效配置 / 作图脚本缺失**：配置不是合法 JSON 或脚本不存在时，退出码 1，写出 `status: failed` 的 `result.json` 与 `preflight.json`；`uncertainty` 记录具体错误。

## 12. 线宽、字体族与 TIFF 字体嵌入的语义

- `line_width` 只通过 `rcParams["lines.linewidth"]` 在绘图前设置，并记录在 `preflight.json.applied` / `notes` 与 `result.json.applied`；`checks` 中不出现线宽条目，也不声称“实测每条线宽”。
- `font` 的请求字体、实际解析字体、缺失字体和回退链只记录在 `applied` / `uncertainty`，不把字体族名称当作可测的文件指标。
- 对 TIFF，`font_embedded` 检查记 `measured: "N/A (rasterized text)"`、`pass: true` 并附 `note`，因为 TIFF 中没有字体对象；对 PDF/EPS 则真实检查字体是否嵌入。
- 对 PDF/EPS，`dpi` 在纯矢量且无嵌入位图时记 `N/A (vector; no embedded raster images)`、`pass: true` 并附 `note`；PDF 含嵌入位图时从 `cm ... Do` 放置矩阵与像素尺寸实测有效 DPI（见第 13 节）；EPS 含位图时无法从文件测得，记 `measured: null`、`pass: null`。

## 13. PDF 内嵌位图的有效 DPI（`imshow` 示例）

本地用 `imshow` 画 20×30 的小矩阵热图（图尺寸 3×2 in），分别以 `dpi=150` 与 `dpi=300` 导出 PDF，再用测量函数读取：

- 150 dpi 导出：嵌入图像对象 349×231 px，页面内容流中的放置矩阵显示尺寸 167.52×110.88 pt（≈2.327×1.540 in），实测有效 DPI `[150.0, 150.0]`；要求 `dpi: 150` 时通过，要求 `dpi: 300` 时 `measured: 150.0, pass: false`。
- 300 dpi 导出：嵌入图像对象 697×462 px，放置尺寸 167.28×110.88 pt，实测有效 DPI `[300.0, 300.0]`；要求 `dpi: 150` 或 `300` 时均通过（要求是下限）。
- `info.methods` 记录 `pypdf` 与 `PDF image placement (cm + Do) effective DPI`。没有把低分辨率图像说成高分辨率：150 dpi 的 PDF 在要求 300 dpi 时如实判失败。EPS 中的位图没有做这项换算，仍记 `measured: null`。
