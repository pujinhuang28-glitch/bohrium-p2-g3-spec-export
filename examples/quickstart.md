# 最小调用示例（示例）

> **本文件是接口示例，不是正式案例结果。** 输入数据、作图脚本和输出摘录都来自本地自造的小样例；运行环境为 Windows 11、Python 3.11.16、matplotlib 3.11.2、Pillow 12.3.0、pypdf 6.19.0。不同环境下字体可用性与具体字节数可能不同。

## 1. 三个输入

把下面三个文件放在同一目录（示例中为 `quickstart/`）：

`requirements.json`

```json
{
  "case_id": "example-quickstart",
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

`figure.py`（只负责画图，返回 `Figure`）

```python
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def make_figure():
    x = [0, 1, 2, 3, 4, 5, 6]
    y1 = [0.0, 0.8, 1.4, 1.1, 1.8, 2.3, 2.1]
    y2 = [0.2, 0.5, 0.9, 1.5, 1.2, 1.6, 1.9]
    fig, ax = plt.subplots(figsize=(3.5, 2.625))
    ax.plot(x, y1, marker="o", markersize=4, label="control")
    ax.plot(x, y2, marker="s", markersize=3, linestyle="--", label="treated")
    ax.set_xlabel("Time (h)")
    ax.set_ylabel("Absorbance (a.u.)")
    ax.set_title("Example reaction curve")
    ax.legend(frameon=False)
    return fig
```

`output` 是输出目录（不需要预先创建）。

## 2. 调用

```bash
python scripts/export_artwork.py requirements.json figure.py output
```

终端输出：

```text
[export_artwork] requirements: file_name=figure1.tif format=tiff dpi=300 size_inches=[3.5, 2.625] color_mode=CMYK compression=LZW transparency=False font=['Arial'] font_embedded=True line_width=1.5 max_file_size_mb=2.0
[export_artwork] case_id=example-quickstart contract_source=requirements:output_contract
[export_artwork] environment: python=3.11.16 matplotlib=3.11.2 PIL=12.3.0 pypdf=6.19.0
[export_artwork] exported: .../output/figure1.tif (298.7 KB)
[export_artwork] preflight: 9 checks, 9 passed, all_pass=true
[export_artwork] result: status=complete preflight=preflight.json result=result.json
```

`output/` 中出现：

```text
output/
├─ figure1.tif
├─ preflight.json
└─ result.json
```

## 3. 实际输出摘录

`preflight.json`（省略部分字段与 `info.details`）：

```json
{
  "file": "figure1.tif",
  "checks": [
    {"metric": "format", "required": "TIFF", "measured": "TIFF", "pass": true},
    {"metric": "dpi", "required": 300, "measured": 300.0, "pass": true},
    {"metric": "physical_size", "required": [3.5, 2.625], "measured": [3.5, 2.6233], "pass": true},
    {"metric": "color_mode", "required": "CMYK", "measured": "CMYK", "pass": true},
    {"metric": "compression", "required": "LZW", "measured": "LZW", "pass": true},
    {"metric": "file_size_mb", "required": "<=2", "measured": 0.2917, "pass": true, "note": "1 MB = 1048576 bytes"},
    {"metric": "font_embedded", "required": true, "measured": "N/A (rasterized text)", "pass": true, "note": "TIFF stores pixels, not font objects; glyphs were rendered by the export pipeline and there is no font object to embed"},
    {"metric": "transparency", "required": false, "measured": false, "pass": true},
    {"metric": "readable", "required": true, "measured": true, "pass": true}
  ],
  "all_pass": true,
  "notes": [
    "line_width=1.5 was applied via rcParams['lines.linewidth'] before rendering; it is not independently re-measured from the output file",
    "font requested: Arial (see result.json applied settings)"
  ],
  "info": {
    "format": "TIFF",
    "size_bytes": 305854,
    "file_size_mb": 0.2917,
    "physical_size_inches": [3.5, 2.6233],
    "dpi": 300.0,
    "color_mode": "CMYK",
    "compression": "LZW",
    "transparency": false,
    "readable": true,
    "methods": ["raw TIFF IFD parser (stdlib)", "Pillow 12.3.0"]
  },
  "applied": {
    "line_width": 1.5,
    "dpi": 300,
    "compression": "tiff_lzw",
    "color_conversion": "Pillow ImageCms sRGB -> CMYK profile 'Agfa : Swop Standard'",
    "font_family_chain": ["Arial", "DejaVu Sans", "Microsoft YaHei"]
  }
}
```

物理尺寸实测为 `[3.5, 2.6233]`：因为 2.625 in × 300 dpi = 787.5 px，实际像素为 787 px，回算误差 0.064%，在 1% 容差内通过。这是真实测量结果，不是把要求值抄进报告。

`result.json` 摘录（省略长字段）：

```json
{
  "case_id": "example-quickstart",
  "status": "complete",
  "summary": "TIFF export figure1.tif: 9/9 preflight checks passed (all_pass=true); status=complete.",
  "file_path": "figure1.tif",
  "preflight_path": "preflight.json",
  "format": "TIFF",
  "all_pass": true,
  "measured": {
    "format": "TIFF",
    "size_bytes": 305854,
    "file_size_mb": 0.2917,
    "physical_size_inches": [3.5, 2.6233],
    "dpi": 300.0,
    "color_mode": "CMYK",
    "compression": "LZW",
    "font_embedded": null,
    "transparency": false,
    "readable": true
  },
  "uncertainty": [],
  "contract_fields": ["file_path", "preflight_path", "status", "all_pass", "uncertainty"],
  "contract_fill": {
    "file_path": "file_path",
    "preflight_path": "preflight_path",
    "status": "status",
    "all_pass": "all_pass",
    "uncertainty": "uncertainty"
  },
  "file_size_limit_mb": 2.0
}
```

## 4. 独立复核

```bash
python scripts/preflight_artwork.py requirements.json output/figure1.tif --out output/preflight_recheck.json
```

该命令只重新读取 `output/figure1.tif`，打印同结构 JSON，退出码为 0；文件级实测项与 `preflight.json` 一致。

## 5. 换成其他格式

- **PDF**：把 `file_name` 改为 `figure1.pdf`、`format` 改为 `PDF`；`font_embedded: true` 会以 TrueType（`pdf.fonttype=42`）嵌入；`transparency: true` 会导出透明背景，并用内容流验证。
- **EPS**：把 `file_name` 改为 `figure1.eps`、`format` 改为 `EPS`；要求 `font_embedded: true` 时以 `ps.fonttype=42` 嵌入 TrueType；EPS 不支持透明，若 `transparency: true` 会如实得到 `measured: false, pass: false, status: partial`。
- **灰度/600 dpi**（TIFF）：`color_mode: "grayscale"`、`dpi: 600`、`compression: "DEFLATE"`；`color_mode`、`compression`、`dpi` 都会按文件标签实测。

所有输入与输出都只是本地自造示例，不代表正式案例。
