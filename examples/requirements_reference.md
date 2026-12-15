# 技术要求、预检与结果字段参考（示例）

> 本文件中的 JSON、数值和文件名都是**示例**，不是正式案例结果。字段别名由 `scripts/artwork_core.py` 的 `ALIASES` 与解析函数决定，本文件与实现保持一致。

## 1. 要求 JSON 示例

```json
{
  "case_id": "example-case",
  "file_name": "figure1.tif",
  "format": "TIFF",
  "physical_size_inches": [3.5, 2.625],
  "dpi": 300,
  "color_mode": "CMYK",
  "compression": "LZW",
  "font": "Arial",
  "font_embedded": true,
  "transparency": false,
  "line_width": 1.5,
  "max_file_size_mb": 2,
  "output_contract": {
    "file_path": {"type": "string"},
    "preflight_path": {"type": "string"},
    "status": {"type": "string"},
    "all_pass": {"type": "boolean"},
    "uncertainty": {"type": "array"}
  }
}
```

等价的中文/嵌套写法（示例）：

```json
{
  "案例编号": "example-case-zh",
  "requirements": {
    "文件名": "图1.tif",
    "格式": "TIFF",
    "物理尺寸": {"width": 89, "height": 66.7, "unit": "mm"},
    "分辨率": "300 dpi",
    "颜色模式": "CMYK",
    "压缩": "LZW",
    "字体": "Arial",
    "字体嵌入": "是",
    "透明度": "否",
    "线宽": 1.5,
    "文件大小上限": "2 MB"
  }
}
```

说明：`physical_size` 的 `89 mm × 66.7 mm` 会换算为约 `3.5039 in × 2.6260 in`；与上例目标 `3.5 × 2.625` 的差异来自示例四舍五入，实际判定按 1% 容差。

## 2. 顶层字段与别名

键名匹配时忽略大小写、空格、连字符和下划线。下表的“常见别名”列出实现中接受的主要写法。

| 规范字段 | 常见别名（英文 / 中文） | 取值说明 |
|---|---|---|
| `file_name` | `file_name`, `filename`, `output_filename`, `output_name`, `output_file`, `figure_name`, `artwork_name`, `target_file`, `target_filename`, `name`, `file` / `文件名`, `输出文件名`, `文件名称`, `目标文件名`, `输出文件`, `图件文件名` | 目标文件名（含扩展名）；可含子目录，但会清除绝对路径与 `..` 片段，保证落在输出目录内。可省略，此时由 `format` 生成 `figure.<ext>` |
| `format` | `format`, `file_format`, `file_type`, `output_format`, `fmt` / `格式`, `文件格式`, `输出格式`, `目标格式` | `tiff`/`tif`、`pdf`、`eps`；大小写不敏感。省略时由 `file_name` 扩展名推断；二者冲突时以显式 `format` 编码并给出警告，文件名保持不变 |
| `physical_size` | `physical_size`, `physicalsize`, `phys_size`, `size`, `figsize`, `figure_size`, `size_inches`, `physical_size_inches`, `dimensions`, `width_height` / `图幅尺寸`, `物理尺寸`, `尺寸`, `画幅尺寸`, `图幅` | 见第 3 节 |
| `dpi` | `dpi`, `resolution`, `resolution_dpi`, `dpi_value`, `resolution_value` / `分辨率`, `dpi值`, `输出分辨率` | 正数；字符串里的第一个数字会被取出（如 `"300 dpi"`）。PDF/EPS 的 `dpi` 只用于栅格化元素，检查规则见第 5 节 |
| `color_mode` | `color_mode`, `color_space`, `colorspace`, `colour_mode`, `colour_space`, `color_model`, `color`, `mode` / `颜色模式`, `色彩模式`, `色彩空间`, `颜色空间`, `色彩` | `RGB`（含 `RGBA`/`color`）、`CMYK`、`GRAYSCALE`（`gray`/`grey`/`灰度`/`黑白`/`L`）；`RGBA`/`LA` 会同时提示 alpha |
| `compression` | `compression`, `tiff_compression`, `compress`, `compression_scheme` / `压缩`, `压缩方式`, `压缩格式` | 规范化：`NONE`（none/raw/uncompressed）、`LZW`、`DEFLATE`（deflate/zip/flate）、`PACKBITS`、`JPEG`、`CCITT` |
| `font` | `font`, `font_family`, `font_name`, `fontfamily`, `fonts`, `font_face` / `字体`, `字体名称`, `字体族` | 字符串、逗号/分号/顿号分隔的列表，或 `{family, embedded}` 对象；常见中文字体名会映射（宋体→SimSun、黑体→SimHei、微软雅黑→Microsoft YaHei、仿宋→FangSong、楷体→KaiTi、思源黑体→Noto Sans CJK SC、思源宋体→Noto Serif CJK SC、苹方→PingFang SC） |
| `font_embedded` | `font_embedded`, `embed_fonts`, `embed_font`, `font_embedding`, `embed_fonts_flag`, `embedded_fonts` / `字体嵌入`, `嵌入字体`, `是否嵌入字体`, `字体嵌入要求` | 布尔；接受 true/false、yes/no、是/否、嵌入/不嵌入 等。`font` 对象里的 `embedded` 也可提供该值；`false` 视为不要求嵌入（不生成该项检查并在 `notes` 说明） |
| `transparency` | `transparency`, `transparent`, `alpha`, `transparent_background`, `background_transparency` / `透明度`, `透明`, `是否透明`, `透明背景`, `透明度要求` | 布尔；也接受 `不透明`/`opaque`/`透明`/`transparent` 等字符串 |
| `line_width` | `line_width`, `linewidth`, `line_width_pt`, `linewidth_pt`, `line_thickness` / `线宽`, `线宽pt`, `线宽要求` | 正数（pt）；绘图前写入 `rcParams["lines.linewidth"]` |
| `max_file_size_mb` | `max_file_size_mb`, `file_size_mb`, `max_filesize_mb`, `filesize_mb`, `size_limit_mb`, `max_size_mb`, `file_size_limit_mb`, `max_file_size`, `file_size_limit`, `filesize_limit` / `文件大小上限`, `文件大小限制`, `最大文件大小`, `文件大小`, `大小上限` | 上限；可用 `max_file_size_kb`/`max_file_size_bytes`/`max_file_size_gb` 或用带单位的字符串/对象（`"2 MB"`、`{"value": 2048, "unit": "KB"}`）。无单位时按 MB |
| `background` | `background`, `background_color`, `facecolor`, `bgcolor` / `背景色`, `背景颜色` | 不透明导出时用作 figure 背景色；默认白色；不可识别的颜色值回退为白色 |
| `case_id` | `case_id`, `caseid`, `caseID` / `案例编号`, `案例id` | 优先级：`--case-id` > 要求 JSON > 发现的 `case.json` |
| `output_contract` | `output_contract`, `outputcontract`, `output_schema`, `contract`, `required_outputs`, `required_fields` / `输出契约`, `输出合同` | 字段名列表、JSON Schema 风格对象或 `{fields: [...]}`；见第 6 节 |

### 嵌套容器

以下对象中的字段会被合并到顶层（同名顶层字段优先）：

`requirements`、`requirement`、`spec`、`specification`、`specs`、`technical_requirements`、`technical_spec`、`export`、`export_spec`、`export_settings`、`export_config`、`export_requirements`、`artwork`、`artwork_spec`、`artwork_requirements`、`target`、`constraints`、`figure`、`output`、`settings`、`config`、`technical`、`case`。

## 3. 物理尺寸写法

支持：

```json
"physical_size": [3.5, 2.625]
"physical_size": {"width": 3.5, "height": 2.625, "unit": "inch"}
"physical_size": {"width_inches": 3.5, "height_inches": 2.625}
"physical_size": {"value": [89, 66.7], "unit": "mm"}
"physical_size": "3.5 x 2.625 in"
"physical_size_mm": [89, 66.7]
"width_mm": 50, "height_mm": 38.1
"size": [10, 7.5], "unit": "cm"
```

- 单位：`in`/`inch`/`inches`/`英寸`、`mm`/`millimeter`/`毫米`、`cm`/`厘米`、`pt`/`point`/`点`/`磅`、`m`/`米`；`px`/`像素` 需要 DPI 才能换算，本 Skill 不做猜测（忽略并警告）。
- 未给出单位时默认按英寸处理；`physical_size_<unit>` 这类键名自带单位，优先于通用 `unit`。
- 键名 `width_*`/`height_*` 的尺寸单位由后缀推断（`_mm`、`_cm`、`_pt`、`_in`/`_inch`/`_inches`），否则使用全局 `unit`。
- 尺寸值必须为正数；解析失败会给出警告，此时不会生成 `physical_size` 检查项。

## 4. 取值示例

| 概念 | 可接受示例 |
|---|---|
| 格式 | `"TIFF"`、`"tif"`、`"pdf"`、`"EPS"` |
| 颜色模式 | `"RGB"`、`"RGBA"`、`"CMYK"`、`"grayscale"`、`"灰度"`、`"黑白"`、`"L"` |
| 压缩 | `"LZW"`、`"tiff_lzw"`、`"deflate"`、`"tiff_deflate"`、`"zip"`、`"none"`、`"raw"`、`"packbits"`、`"jpeg"` |
| 字体 | `"Arial"`、`"Times New Roman"`、`"DejaVu Sans"`、`"宋体"`、`"Microsoft YaHei"`、`"Arial, Helvetica"`、`{"family": "Arial", "embedded": true}` |
| 透明度/嵌入 | `true`/`false`、`"true"`/`"false"`、`"yes"`/`"no"`、`"是"`/`"否"`、`"透明"`/`"不透明"`、`"嵌入"`/`"不嵌入"` |
| 文件大小上限 | `2`、`"2 MB"`、`"2048 KB"`、`{"value": 2, "unit": "MB"}`、`file_size_bytes: 2097152` |

## 5. `preflight.json` 的检查项

顶层：`file`、`checks`、`all_pass`、`notes`、`info`、`applied`、`required`、`tool`、`generated_at`。

每个 `checks` 条目：

```json
{"metric": "color_mode", "required": "CMYK", "measured": "CMYK", "pass": true}
```

可能出现的 `metric`：

| metric | 何时出现 | 判定（示例） |
|---|---|---|
| `format` | 总是 | 文件头魔数与要求格式一致 |
| `dpi` | 要求了 `dpi` | TIFF 读标签；PDF/EPS 无嵌入位图时记 `N/A (vector; no embedded raster images)` 并通过；PDF 含嵌入位图时由 `cm ... Do` 放置矩阵与像素尺寸计算有效 DPI，要求全部图像 ≥ 要求值（2% 容差）；EPS 含位图时 `measured=null, pass=null` |
| `physical_size` | 要求了物理尺寸 | 见第 5.1 节；误差 ≤1% |
| `color_mode` | 要求了颜色模式 | 数值相等；PDF/EPS 灰度内容可接受 RGB 要求；否则失败 |
| `compression` | 要求了压缩 | TIFF 标签；PDF 检测 `/FlateDecode`（`DEFLATE`）或无压缩（`NONE`）；EPS 恒为 `NONE` |
| `file_size_mb` | 要求了大小上限 | 实测 MB ≤ 上限；`required` 形如 `"<=2"` |
| `font_embedded` | 要求 `font_embedded: true` | PDF/EPS 查嵌入；TIFF 记 `N/A (rasterized text)` 并通过 |
| `transparency` | 要求了透明度 | TIFF 查 alpha；PDF 查背景绘制；EPS 恒为 `false` |
| `readable` | 总是 | 文件可解析/可解码 |
| `glyphs` | 仅有渲染期缺字警告时追加 | 有缺字警告即失败，并写入 `uncertainty` |

`all_pass` 为所有 `checks` 的 `pass` 均为 `true` 才为 `true`；`measured=null, pass=null` 表示未测得（例如 EPS 含嵌入位图时的有效 DPI），此时 `all_pass` 为 `false`，`status` 为 `partial`。

### 5.1 物理尺寸测量口径

| 格式 | 测量来源 | 换算 |
|---|---|---|
| TIFF | `ImageWidth`/`ImageLength`（像素）与 `XResolution`/`YResolution`（DPI，注意 ResolutionUnit=cm 时 ×2.54） | 像素 ÷ DPI = 英寸 |
| PDF | 第一页 `MediaBox` 宽度与高度（pt） | pt ÷ 72 = 英寸 |
| EPS | `%%HiResBoundingBox`（优先）或 `%%BoundingBox` 的宽高（pt） | pt ÷ 72 = 英寸 |

TIFF 的像素取整会带来很小误差（例如 2.625 in × 300 dpi = 787.5 px，实际 787 px → 2.6233 in，误差 0.064%），在 1% 容差内。若要求精度更高，请让 `physical_size` 与 `dpi` 的乘积接近整数像素。

## 6. `result.json` 与 `output_contract`

固定字段见 `README.md`。`output_contract` 读取顺序：

1. `--case-file` 指定的文件；
2. 要求 JSON 顶层的 `output_contract` / `outputContract` / `output_schema` / 中文键；
3. 要求 JSON 同目录、上级目录、`/input`、当前目录的 `case.json`（含 `case.jsonc`）；
4. 同位置的 `task.md` 中 JSON 代码块里出现的 `output_contract`（尽力解析）。

`output_contract` 可以是字段名列表：

```json
"output_contract": ["file_path", "preflight_path", "status", "all_pass", "uncertainty"]
```

也可以是对象：

```json
"output_contract": {
  "file_path": {"type": "string"},
  "preflight_path": {"type": "string"},
  "status": {"type": "string", "enum": ["complete", "partial", "failed"]},
  "all_pass": {"type": "boolean"},
  "file_size_mb": {"type": "number"},
  "uncertainty": {"type": "array"}
}
```

字段名映射规则（按名称关键词）：

| 合同字段名（示例） | 映射到 |
|---|---|
| `case_id` / `案例编号` | 案例编号 |
| `status` / `状态` | `complete` / `partial` / `failed` |
| `all_pass` / `passed` | 布尔汇总 |
| `file_path` / `exported_file` / `artwork_path` / `figure_path` / `output_file` / `文件路径` / `导出文件` | 导出文件相对输出目录的路径（发生回退时为实际文件） |
| `preflight_path` / `preflight_file` / `preflight_report_path` | `"preflight.json"` |
| `preflight` / `preflight_report` / `preflight_json` | 完整预检对象 |
| `checks` / `qa_checks` / `preflight_checks` | 检查列表 |
| `failed_checks` | 未通过检查的 `metric` 列表（名称含 `count` 时为数量） |
| `file_size_mb` / `size_mb` | 实测文件大小（MB） |
| `file_size_bytes` | 实测字节数 |
| `format` / `file_format` | 实测格式 |
| `dpi` / `resolution` | 实测 DPI（或矢量 N/A 字符串） |
| `physical_size` / `size_inches` | 实测物理尺寸 `[宽, 高]`（英寸） |
| `color_mode` / `color_space` | 实测颜色模式 |
| `compression` | 实测压缩方式 |
| `font_embedded` / `font` + `embed` | 实测字体嵌入（布尔/`null`/`N/A` 字符串） |
| `transparency` / `alpha` | 实测透明度（布尔） |
| `line_width` / `linewidth` | 应用的线宽（来自 `applied`） |
| `uncertainty` / `limitations` / `uncertainty_notes` | 不确定性/限制列表（单数形式取第一条） |
| `notes` | 说明列表 |
| `summary` / `result_summary` | 一行摘要 |
| `method` | 流程说明 |
| `environment` / `env` | 环境探测摘要 |
| `applied` | 实际应用设置 |
| `required` / `requirements` | 规范化后的要求回显 |
| `measured` / `metrics` | 实测摘要对象 |
| `tool` / `version` | 工具与版本 |
| `elapsed_sec` / `runtime` | 耗时 |
| 名称含 `files` / `paths` / `artifacts` / `outputs` 的复数路径字段 | 路径列表（含导出文件、`preflight.json`、`result.json` 等按名称选择） |
| 其他未识别字段 | 兜底对象 `{"summary": ..., "available_fields": [...]}`，`contract_fill` 标为 `fallback` |

字段若带 `type` 描述，会按 `array` / `object` / `string` / `boolean` / `number` / `integer` 做类型规整（例如单个路径按 `array` 包装为列表）。`contract_fill` 逐字段记录实际映射方式，便于核对。

## 7. 退出码与状态

| 退出码 / 字段 | 含义 |
|---|---|
| `export_artwork.py` 退出码 0 | 目标文件已产出，`preflight.json` 与 `result.json` 已写入；`all_pass` 可能为 `false` |
| `export_artwork.py` 退出码 1 | 硬失败：配置/作图脚本不可用、matplotlib 缺失、导出异常、无目标文件 |
| `preflight_artwork.py` 退出码 0 / 2 / 1 | 全部通过 / 报告已生成但未全通过 / 输入输出错误 |
| `status: complete` | 目标格式文件产出且所有检查通过，无回退 |
| `status: partial` | 文件已产出，但有检查失败/未测，或发生格式回退（如 TIFF→PDF） |
| `status: failed` | 没有目标文件，`uncertainty`/`summary` 说明原因 |
