#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G3 artwork export / preflight shared core.

Standard library only at import time. Optional dependencies (matplotlib,
Pillow, pypdf, numpy, pandas, ghostscript, pdftoppm, ...) are probed at run
time and never imported unconditionally.

This module contains:
  * requirements JSON normalisation (English/Chinese key aliases, units)
  * file measurement (TIFF tag parser + optional Pillow, PDF pypdf + raw
    fallback, EPS PostScript parser)
  * preflight report construction
  * output_contract field filling
  * environment / capability probe
  * built-in self-test (``--self-test``)
"""
from __future__ import annotations

import argparse
import copy
import importlib
import io
import json
import math
import os
import platform
import re
import shutil
import struct
import sys
import tempfile
import warnings
import zlib
from pathlib import Path

VERSION = "1.0.0"
TOOL_NAME = "artwork-preflight"
MB = 1024 * 1024


class RequirementError(ValueError):
    """Raised when the technical requirements JSON cannot be interpreted."""


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def now_iso() -> str:
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


def read_bytes(path) -> bytes:
    with open(str(path), "rb") as fh:
        return fh.read()


def read_json_file(path):
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise RequirementError("not valid JSON: %s" % path)


def write_json(path, obj) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2, default=_json_default)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(str(tmp), str(p))


def _json_default(obj):
    if isinstance(obj, Path):
        return str(obj)
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    return str(obj)


def rel_posix(path, root) -> str:
    try:
        return Path(os.path.relpath(str(path), str(root))).as_posix()
    except Exception:
        return Path(path).name


def norm_key(key) -> str:
    return re.sub(r"[\s_\-]+", "", str(key).strip().lower())


def norm_field_name(name) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(name).strip().lower())


def safe_relative_name(name) -> str:
    """Keep a user supplied output name inside the output directory."""
    s = str(name).replace("\\", "/").strip().strip("\"'")
    parts = []
    for part in s.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            continue
        if ":" in part:
            part = part.split(":", 1)[-1]
            if not part:
                continue
        parts.append(part)
    if not parts:
        raise RequirementError("file_name is empty")
    return "/".join(parts)


def _fmt_num(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f):
        return str(int(f))
    return ("%.4f" % f).rstrip("0").rstrip(".")


def _round(v, nd=4):
    if v is None:
        return None
    try:
        return round(float(v), nd)
    except (TypeError, ValueError):
        return v


def _to_float(v):
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", v.replace(",", "."))
        if m:
            try:
                return float(m.group(0))
            except ValueError:
                return None
    if isinstance(v, (list, tuple)) and v:
        return _to_float(v[0])
    if isinstance(v, dict):
        for k in ("value", "val", "amount", "dpi", "resolution", "size"):
            if k in v:
                return _to_float(v[k])
    return None


def _to_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        if v in (0, 1):
            return bool(v)
        return None
    if isinstance(v, str):
        s = v.strip().lower()
        s = s.replace(" ", "")
        if s in ("true", "yes", "y", "1", "on", "是", "有", "需要", "开启", "透明", "嵌入", "required", "embed"):
            return True
        if s in ("false", "no", "n", "0", "off", "否", "无", "不需要", "关闭", "不透明", "不嵌入", "opaque"):
            return False
        if "不透明" in s or "not transparent" in s or "opaque" in s:
            return False
        if "透明" in s or "transparent" in s:
            return True
        if "不嵌入" in s or "not embed" in s or "noembed" in s:
            return False
        if "嵌入" in s or "embed" in s:
            return True
    return None


# ---------------------------------------------------------------------------
# requirement normalisation
# ---------------------------------------------------------------------------

ALIASES = {
    "file_name": [
        "file_name", "filename", "output_filename", "output_name", "output_file",
        "figure_name", "artwork_name", "target_file", "target_filename", "name",
        "file", "target_file_name",
        "文件名", "输出文件名", "文件名称", "目标文件名", "输出文件", "图件文件名",
    ],
    "format": [
        "format", "file_format", "file_type", "output_format", "fmt",
        "格式", "文件格式", "输出格式", "目标格式",
    ],
    "physical_size": [
        "physical_size", "physicalsize", "phys_size", "size", "figsize",
        "figure_size", "size_inches", "physical_size_inches", "dimensions",
        "width_height", "图幅尺寸", "物理尺寸", "尺寸", "画幅尺寸", "图幅",
    ],
    "physical_size_mm": ["physical_size_mm", "size_mm", "尺寸mm"],
    "physical_size_cm": ["physical_size_cm", "size_cm", "尺寸cm"],
    "physical_size_pt": ["physical_size_pt", "size_pt", "尺寸pt"],
    "physical_size_in": ["physical_size_in", "physical_size_inch", "size_in", "size_inch", "尺寸in"],
    "size_unit": ["unit", "size_unit", "length_unit", "units", "单位", "尺寸单位", "长度单位"],
    "width": ["width", "width_in", "width_inches", "width_inch", "width_mm",
              "width_cm", "width_pt", "宽度", "宽"],
    "height": ["height", "height_in", "height_inches", "height_inch", "height_mm",
               "height_cm", "height_pt", "高度", "高"],
    "dpi": ["dpi", "ppi", "resolution", "resolution_dpi", "dpi_value",
            "resolution_value", "分辨率", "dpi值", "输出分辨率"],
    "color_mode": ["color_mode", "color_space", "colorspace", "colour_mode",
                   "colour_space", "color_model", "color", "mode",
                   "颜色模式", "色彩模式", "色彩空间", "颜色空间", "色彩"],
    "compression": ["compression", "tiff_compression", "compress",
                    "compression_scheme", "压缩", "压缩方式", "压缩格式"],
    "font": ["font", "font_family", "font_name", "fontfamily", "fonts",
             "font_face", "字体", "字体名称", "字体族"],
    "font_embedded": ["font_embedded", "embed_fonts", "embed_font",
                      "font_embedding", "embed_fonts_flag", "embedded_fonts",
                      "字体嵌入", "嵌入字体", "是否嵌入字体", "字体嵌入要求"],
    "transparency": ["transparency", "transparent", "alpha",
                     "transparent_background", "background_transparency",
                     "透明度", "透明", "是否透明", "透明背景", "透明度要求"],
    "line_width": ["line_width", "linewidth", "line_width_pt", "linewidth_pt",
                   "line_thickness", "线宽", "线宽pt", "线宽要求"],
    "max_file_size": ["max_file_size", "file_size", "file_size_limit",
                      "file_size_limit_mb", "filesize_limit", "max_filesize",
                      "max_size", "size_limit",
                      "文件大小上限", "文件大小限制", "最大文件大小", "文件大小", "大小上限"],
    "max_file_size_mb": ["max_file_size_mb", "file_size_mb", "max_filesize_mb",
                         "filesize_mb", "size_limit_mb", "max_size_mb",
                         "文件大小mb", "文件大小上限mb"],
    "max_file_size_kb": ["max_file_size_kb", "file_size_limit_kb", "file_size_kb",
                         "文件大小kb"],
    "max_file_size_bytes": ["max_file_size_bytes", "file_size_limit_bytes",
                            "file_size_bytes", "文件大小bytes"],
    "max_file_size_gb": ["max_file_size_gb", "file_size_limit_gb", "file_size_gb"],
    "background": ["background", "background_color", "facecolor", "bgcolor",
                   "背景色", "背景颜色"],
    "case_id": ["case_id", "caseid", "case编号", "案例编号", "案例id"],
    "output_contract": ["output_contract", "outputcontract", "output_schema",
                        "contract", "输出契约", "输出合同"],
}

_ALIAS_INDEX = {}
for _canon, _names in ALIASES.items():
    for _n in _names:
        _ALIAS_INDEX[norm_key(_n)] = _canon

_CONTAINER_KEYS = {
    norm_key(x) for x in [
        "requirements", "requirement", "spec", "specification", "specs",
        "technical_requirements", "technical_spec", "export", "export_spec",
        "export_settings", "export_config", "artwork", "artwork_spec",
        "target", "constraints", "figure", "output", "settings", "config",
        "technical", "export_requirements", "artwork_requirements",
    ]
}

_UNIT_TO_INCH = {
    "in": 1.0, "inch": 1.0, "inches": 1.0, "英寸": 1.0,
    "mm": 1.0 / 25.4, "millimeter": 1.0 / 25.4, "millimeters": 1.0 / 25.4, "毫米": 1.0 / 25.4,
    "cm": 1.0 / 2.54, "centimeter": 1.0 / 2.54, "centimeters": 1.0 / 2.54, "厘米": 1.0 / 2.54,
    "pt": 1.0 / 72.0, "point": 1.0 / 72.0, "points": 1.0 / 72.0, "点": 1.0 / 72.0, "磅": 1.0 / 72.0,
    "px": None, "pixel": None, "pixels": None, "像素": None,
    "m": 39.37007874015748, "meter": 39.37007874015748, "米": 39.37007874015748,
}

_CN_FONT_MAP = {
    "宋体": "SimSun", "新宋体": "NSimSun", "黑体": "SimHei",
    "微软雅黑": "Microsoft YaHei", "仿宋": "FangSong", "楷体": "KaiTi",
    "华文宋体": "STSong", "思源黑体": "Noto Sans CJK SC",
    "思源宋体": "Noto Serif CJK SC", "苹方": "PingFang SC",
}


def flatten_config(raw):
    """Merge nested requirement containers; top level wins."""
    if not isinstance(raw, dict):
        raise RequirementError("requirements JSON must be a JSON object")
    flat = {}

    def absorb(obj, depth=0):
        if not isinstance(obj, dict) or depth > 3:
            return
        for k, v in obj.items():
            if isinstance(v, dict) and norm_key(k) in _CONTAINER_KEYS:
                absorb(v, depth + 1)
        for k, v in obj.items():
            if isinstance(v, dict) and norm_key(k) in _CONTAINER_KEYS:
                continue
            flat[k] = v

    absorb(raw)
    for k, v in raw.items():
        if isinstance(v, dict) and norm_key(k) in _CONTAINER_KEYS:
            continue
        flat[k] = v
    return flat


def _unit_factor(unit) -> float:
    if unit is None:
        return 1.0
    u = str(unit).strip().lower().replace(" ", "").replace(".", "")
    if u in ("", "inch", "in", "inches", "英寸"):
        return 1.0
    if u in _UNIT_TO_INCH and _UNIT_TO_INCH[u] is not None:
        return _UNIT_TO_INCH[u]
    return None


def _parse_size_value(value, unit_hint, warnings_):
    def convert(num, unit):
        f = _unit_factor(unit)
        if f is None:
            warnings_.append("unsupported size unit '%s'; value ignored" % unit)
            return None
        try:
            n = float(num)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(n) or n <= 0:
            return None
        return n * f

    if isinstance(value, dict):
        unit = (value.get("unit") or value.get("units") or value.get("unit_name")
                or value.get("单位") or unit_hint)
        w = None
        h = None
        explicit_unit = None
        for k, kunit in (("width_inches", "inch"), ("width_inch", "inch"),
                         ("width_in", "inch"), ("width_mm", "mm"),
                         ("width_cm", "cm"), ("width_pt", "pt"),
                         ("width", None), ("w", None), ("x", None),
                         ("宽度", None), ("宽", None)):
            if k in value:
                w = value[k]
                if kunit:
                    explicit_unit = kunit
                break
        for k, kunit in (("height_inches", "inch"), ("height_inch", "inch"),
                         ("height_in", "inch"), ("height_mm", "mm"),
                         ("height_cm", "cm"), ("height_pt", "pt"),
                         ("height", None), ("h", None), ("y", None),
                         ("高度", None), ("高", None)):
            if k in value:
                h = value[k]
                if kunit:
                    explicit_unit = kunit
                break
        if explicit_unit:
            unit = explicit_unit
        if w is not None and h is not None:
            ww, hh = convert(w, unit), convert(h, unit)
            if ww and hh:
                return [ww, hh]
        for k in ("value", "val", "size", "dimensions", "physical_size", "尺寸"):
            if k in value:
                return _parse_size_value(value[k], unit, warnings_)
        return None
    if isinstance(value, (list, tuple)):
        if len(value) >= 2:
            ww, hh = convert(value[0], unit_hint), convert(value[1], unit_hint)
            if ww and hh:
                return [ww, hh]
        return None
    if isinstance(value, str):
        s = value.strip()
        unit = unit_hint
        low = s.lower()
        for token, u in (("mm", "mm"), ("毫米", "mm"), ("cm", "cm"), ("厘米", "cm"),
                         ("inch", "inch"), ("inches", "inch"), ("英寸", "inch"),
                         ("pt", "pt"), ("px", "px")):
            if re.search(r"(?<![a-z])" + re.escape(token) + r"(?![a-z])", low) or (
                    token in ("毫米", "厘米", "英寸") and token in s):
                unit = u
                break
        nums = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", s)
        if len(nums) >= 2:
            ww, hh = convert(nums[0], unit), convert(nums[1], unit)
            if ww and hh:
                return [ww, hh]
        return None
    return None


def _parse_dpi(value):
    if isinstance(value, dict):
        for k in ("dpi", "value", "resolution", "x", "width"):
            if k in value:
                return _parse_dpi(value[k])
        return None
    if isinstance(value, (list, tuple)):
        vals = [_to_float(x) for x in value[:2]]
        vals = [v for v in vals if v]
        if len(vals) == 2 and abs(vals[0] - vals[1]) > 0.01:
            return vals[0]
        return vals[0] if vals else None
    f = _to_float(value)
    if f is None or not math.isfinite(f) or f <= 0:
        return None
    return f


def _parse_color_mode(value):
    if isinstance(value, dict):
        for k in ("value", "mode", "color_mode", "space", "name"):
            if k in value:
                return _parse_color_mode(value[k])
        return None
    s = str(value).strip().lower().replace("_", " ")
    compact = s.replace(" ", "")
    alpha_hint = False
    if any(k in compact for k in ("rgba", "la", "alpha", "透明")):
        alpha_hint = True
    if "cmyk" in compact or "c m y k" in s or "四色" in s:
        return "CMYK", alpha_hint
    if any(k in compact for k in ("grayscale", "greyscale", "gray", "grey", "灰度",
                                  "黑白", "单色", "mono")) or compact in ("l",):
        return "GRAYSCALE", alpha_hint
    if "rgb" in compact or "彩色" in s or "真彩" in s or "color" in compact or "colour" in compact:
        return "RGB", alpha_hint
    if compact in ("1", "1bit", "二值"):
        return "GRAYSCALE", alpha_hint
    return None, alpha_hint


def _parse_compression(value):
    if isinstance(value, dict):
        for k in ("value", "scheme", "name", "type"):
            if k in value:
                return _parse_compression(value[k])
        return None
    s = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if s in ("", "none", "raw", "uncompressed", "no", "off", "不压缩", "无"):
        return "NONE"
    if "lzw" in s:
        return "LZW"
    if any(k in s for k in ("deflate", "zip", "flate")):
        return "DEFLATE"
    if "packbits" in s or "pack_bits" in s:
        return "PACKBITS"
    if "jpeg" in s or "jpg" in s:
        return "JPEG"
    if "ccitt" in s or "fax" in s or "group4" in s:
        return "CCITT"
    return str(value).strip().upper()


def _parse_font(value):
    names = []
    embedded = None

    def add(item):
        if isinstance(item, dict):
            nonlocal embedded
            for k in ("embedded", "embed", "font_embedded", "嵌入"):
                if k in item:
                    b = _to_bool(item[k])
                    if b is not None:
                        embedded = b
            for k in ("family", "name", "font", "font_family", "family_name", "字体"):
                if k in item:
                    add(item[k])
                    return
        elif isinstance(item, (list, tuple)):
            for x in item:
                add(x)
        elif item is not None:
            s = str(item).strip().strip("\"'")
            for part in re.split(r"[,，;；、/|]", s):
                part = part.strip().strip("\"'")
                if part:
                    names.append(_CN_FONT_MAP.get(part, part))

    add(value)
    out = []
    for n in names:
        if n not in out:
            out.append(n)
    return (out or None), embedded


def _parse_file_size(value, key_unit, warnings_):
    unit = key_unit
    val = value
    if isinstance(val, dict):
        if val.get("unit") or val.get("units") or val.get("单位"):
            unit = val.get("unit") or val.get("units") or val.get("单位")
        for k in ("value", "val", "limit", "max", "size", "bytes", "上限"):
            if k in val:
                val = val[k]
                break
    if isinstance(val, str):
        low = val.strip().lower()
        munit = re.search(r"(gb|gib|mb|mib|kb|kib|bytes?|b)\b", low)
        if munit:
            found = munit.group(1)
            if found.startswith("g"):
                unit = "gb"
            elif found.startswith("m"):
                unit = "mb"
            elif found.startswith("k"):
                unit = "kb"
            else:
                unit = "bytes"
    num = _to_float(val)
    if num is None or not math.isfinite(num) or num <= 0:
        return None
    unit = str(unit or "mb").strip().lower()
    if unit in ("mb", "mib", "兆", "m"):
        return num
    if unit in ("kb", "kib", "k"):
        return num / 1024.0
    if unit in ("gb", "gib", "g"):
        return num * 1024.0
    if unit in ("byte", "bytes", "b"):
        return num / float(MB)
    warnings_.append("unsupported file size unit '%s'; assuming MB" % unit)
    return num


def _parse_physical_size(idx, warnings_):
    global_unit = None
    for alias in ALIASES["size_unit"]:
        v = idx.get(norm_key(alias))
        if isinstance(v, str) and v.strip():
            global_unit = v.strip()
            break
    for canonical, unit_hint in (
        ("physical_size", None), ("physical_size_mm", "mm"),
        ("physical_size_cm", "cm"), ("physical_size_pt", "pt"),
        ("physical_size_in", "inch"),
    ):
        for alias in ALIASES[canonical]:
            key = norm_key(alias)
            if key in idx:
                v = idx[key]
                if v is None:
                    continue
                if isinstance(v, (int, float)) and canonical == "physical_size":
                    # a bare number is not a physical size pair
                    continue
                got = _parse_size_value(v, unit_hint or global_unit, warnings_)
                if got:
                    return got, canonical
    # width + height pair
    def find_side(keys, labels):
        for k in keys:
            v = idx.get(norm_key(k))
            if v is None:
                continue
            unit = global_unit
            low = k.lower()
            if low.endswith("_mm") or "毫米" in k:
                unit = "mm"
            elif low.endswith("_cm") or "厘米" in k:
                unit = "cm"
            elif low.endswith("_pt"):
                unit = "pt"
            elif low.endswith("_in") or low.endswith("_inch") or low.endswith("_inches"):
                unit = "inch"
            f = _to_float(v)
            if f is None or f <= 0:
                continue
            fac = _unit_factor(unit)
            if fac is None:
                warnings_.append("unsupported width/height unit '%s'" % unit)
                continue
            return f * fac, unit
        return None, None

    w, wu = find_side(["width", "width_in", "width_inches", "width_inch",
                       "width_mm", "width_cm", "width_pt", "宽度", "宽"],
                      ["width"])
    h, hu = find_side(["height", "height_in", "height_inches", "height_inch",
                       "height_mm", "height_cm", "height_pt", "高度", "高"],
                      ["height"])
    if w and h:
        return [w, h], "width/height"
    return None, None


def normalize_requirements(raw, source=None):
    """Normalise a requirements JSON object into a stable dictionary."""
    flat = flatten_config(raw)
    idx = {norm_key(k): v for k, v in flat.items() if v is not None}
    warnings_ = []

    def get(canonical):
        for alias in ALIASES[canonical]:
            key = norm_key(alias)
            if key in idx and idx[key] not in (None, "", [], {}):
                return idx[key]
        return None

    # ---- target name / format
    file_name_raw = get("file_name")
    file_name = None
    if isinstance(file_name_raw, dict):
        for k in ("name", "file_name", "value", "filename"):
            if k in file_name_raw:
                file_name_raw = file_name_raw[k]
                break
    if file_name_raw is not None:
        file_name = safe_relative_name(file_name_raw)

    fmt_raw = get("format")
    fmt = None
    if fmt_raw is not None:
        fmt_text = str(fmt_raw).strip().strip(".").lower()
        if fmt_text in ("tif",):
            fmt = "tiff"
        elif fmt_text in ("ps", "epsf"):
            fmt = "eps"
        elif fmt_text in ("jpeg", "jpg"):
            fmt = "jpg"
        elif "tiff" in fmt_text or "tif" in fmt_text:
            fmt = "tiff"
        elif "pdf" in fmt_text:
            fmt = "pdf"
        elif "eps" in fmt_text or fmt_text in ("postscript", "ps"):
            fmt = "eps"
        else:
            fmt = fmt_text
    ext_from_name = None
    if file_name and "." in file_name.split("/")[-1]:
        ext = file_name.rsplit(".", 1)[1].lower()
        if ext == "tif":
            ext = "tiff"
        ext_from_name = ext
    if fmt is None and ext_from_name in ("tiff", "pdf", "eps"):
        fmt = ext_from_name
    if file_name is None:
        if fmt not in ("tiff", "pdf", "eps"):
            raise RequirementError(
                "cannot determine target file: neither file_name nor a supported "
                "format (TIFF/PDF/EPS) was found")
        file_name = "figure." + {"tiff": "tif", "pdf": "pdf", "eps": "eps"}[fmt]
    if fmt is None:
        if ext_from_name in ("tiff", "pdf", "eps"):
            fmt = ext_from_name
        else:
            raise RequirementError("cannot determine target format from requirements")
    if ext_from_name != fmt:
        if ext_from_name in ("tiff", "pdf", "eps"):
            warnings_.append(
                "file_name extension '%s' conflicts with format '%s'; "
                "explicit format is used for encoding and file_name is preserved"
                % (ext_from_name, fmt))
        else:
            warnings_.append(
                "file_name '%s' has no/unknown extension; explicit format '%s' used"
                % (file_name, fmt))

    # ---- physical size
    size_inches, size_source = _parse_physical_size(idx, warnings_)

    # ---- dpi
    dpi_raw = get("dpi")
    dpi = _parse_dpi(dpi_raw) if dpi_raw is not None else None
    if dpi is not None and dpi > 0 and abs(dpi - round(dpi)) < 1e-6:
        dpi = int(round(dpi))

    # ---- color mode
    cm_raw = get("color_mode")
    color_mode = None
    alpha_hint = False
    if cm_raw is not None:
        color_mode, alpha_hint = _parse_color_mode(cm_raw)
        if color_mode is None:
            warnings_.append("unrecognised color_mode '%s'" % cm_raw)

    # ---- compression
    comp_raw = get("compression")
    compression = None
    if comp_raw is not None:
        compression = _parse_compression(comp_raw)

    # ---- font / embedding
    font_raw = get("font")
    font, font_embedded_from_font = _parse_font(font_raw) if font_raw is not None else (None, None)
    fe_raw = get("font_embedded")
    font_embedded = _to_bool(fe_raw) if fe_raw is not None else font_embedded_from_font
    if fe_raw is not None and _to_bool(fe_raw) is None:
        warnings_.append("unrecognised font_embedded value '%s'" % fe_raw)

    # ---- transparency
    tr_raw = get("transparency")
    transparency = _to_bool(tr_raw) if tr_raw is not None else None
    if tr_raw is not None and transparency is None:
        warnings_.append("unrecognised transparency value '%s'" % tr_raw)
    if transparency is None and alpha_hint:
        transparency = True

    # ---- line width
    lw_raw = get("line_width")
    line_width = _to_float(lw_raw) if lw_raw is not None else None
    if line_width is not None and (line_width <= 0 or not math.isfinite(line_width)):
        warnings_.append("invalid line_width %r ignored" % (lw_raw,))
        line_width = None

    # ---- file size limit
    max_file_size_mb = None
    for canonical, unit in (("max_file_size_mb", "mb"), ("max_file_size_kb", "kb"),
                            ("max_file_size_bytes", "bytes"), ("max_file_size_gb", "gb"),
                            ("max_file_size", None)):
        v = get(canonical)
        if v is not None:
            got = _parse_file_size(v, unit, warnings_)
            if got:
                max_file_size_mb = got
                break

    # ---- background
    bg = get("background")
    background = str(bg).strip() if isinstance(bg, (str, int, float)) else None

    # ---- case / contract
    case_id = get("case_id")
    if case_id is not None:
        case_id = str(case_id)
    contract = get("output_contract")

    # ---- unknown top-level keys (for transparency / notes)
    known_keys = set(_ALIAS_INDEX.keys())
    unknown = []
    for k in idx:
        if k not in known_keys and k not in _CONTAINER_KEYS:
            unknown.append(k)

    req = {
        "file_name": file_name,
        "format": fmt,
        "dpi": dpi,
        "size_inches": [round(size_inches[0], 6), round(size_inches[1], 6)] if size_inches else None,
        "size_source": size_source,
        "color_mode": color_mode,
        "compression": compression,
        "font": font,
        "font_embedded": font_embedded,
        "transparency": transparency,
        "line_width": line_width,
        "max_file_size_mb": max_file_size_mb,
        "background": background,
        "case_id": case_id,
        "output_contract": contract,
        "warnings": warnings_,
        "unknown_keys": unknown,
        "source": str(source) if source else None,
        "raw_keys": list(flat.keys()),
    }
    return req


def normalized_requirements_public(req):
    """A JSON-friendly echo of the normalised requirements (no raw blobs)."""
    out = {}
    for k, v in req.items():
        if k in ("raw_keys",):
            continue
        if k == "warnings":
            out["warnings"] = list(v)
        elif k == "output_contract":
            out["output_contract"] = v
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------------------
# environment probe / ICC profile discovery
# ---------------------------------------------------------------------------

_PROBE_CACHE = None
_ICC_CACHE = None


def _module_info(import_name):
    try:
        mod = importlib.import_module(import_name)
        ver = getattr(mod, "__version__", None) or getattr(mod, "version", None) or "unknown"
        return {"available": True, "version": str(ver)}
    except Exception as exc:  # ImportError, OSError, ...
        return {"available": False, "version": None,
                "error": "%s: %s" % (type(exc).__name__, exc)}


def find_cmyk_icc():
    """Locate a usable CMYK ICC profile (optional colour management)."""
    global _ICC_CACHE
    if _ICC_CACHE is not None:
        return copy.deepcopy(_ICC_CACHE) if _ICC_CACHE else None
    found = None
    try:
        from PIL import ImageCms
    except Exception:
        _ICC_CACHE = None
        return None
    candidates = []
    env = os.environ.get("ARTWORK_CMYK_ICC")
    if env:
        candidates.append(Path(env))
    dirs = [
        Path("/usr/share/color/icc"), Path("/usr/local/share/color/icc"),
        Path("/usr/share/icc"), Path("/Library/ColorSync/Profiles"),
        Path("/System/Library/ColorSync/Profiles"),
        Path(os.environ.get("WINDIR", "C:/Windows")) / "System32" / "spool" / "drivers" / "color",
    ]
    preferred_names = ("swop", "fogra", "iso_coated", "isocoated", "coated",
                       "default_cmyk", "rswop", "cmyk")
    collected = []
    for d in dirs:
        try:
            if not d.is_dir():
                continue
            for p in d.rglob("*"):
                if p.is_file() and p.suffix.lower() in (".icc", ".icm"):
                    low = p.name.lower()
                    pr = 0 if any(n in low for n in preferred_names) else 1
                    collected.append((pr, str(p)))
        except Exception:
            continue
    collected.sort()
    candidates.extend(Path(p) for _, p in collected)
    seen = set()
    for p in candidates:
        sp = str(p)
        if sp in seen or not p.is_file():
            continue
        seen.add(sp)
        try:
            prof = ImageCms.getOpenProfile(sp)
            space = str(getattr(prof.profile, "xcolor_space", "")).strip().upper()
            if space == "CMYK":
                found = {"path": sp,
                         "description": str(ImageCms.getProfileDescription(prof)).strip()}
                break
        except Exception:
            continue
    _ICC_CACHE = found
    return copy.deepcopy(found) if found else None


def probe_environment(refresh=False):
    """Probe optional libraries / tools without failing on missing pieces."""
    global _PROBE_CACHE
    if _PROBE_CACHE is not None and not refresh:
        return copy.deepcopy(_PROBE_CACHE)
    libs = {
        "matplotlib": _module_info("matplotlib"),
        "PIL": _module_info("PIL"),
        "pypdf": _module_info("pypdf"),
        "numpy": _module_info("numpy"),
        "pandas": _module_info("pandas"),
    }
    tools = {}
    for name in ("gs", "gswin64c", "ps2pdf", "pdfinfo", "pdftoppm", "mutool",
                 "magick", "convert", "fc-list"):
        tools[name] = shutil.which(name)
    icc = None
    if libs["PIL"]["available"]:
        try:
            icc = find_cmyk_icc()
        except Exception:
            icc = None
    caps = {
        "tiff_export": bool(libs["matplotlib"]["available"] and libs["PIL"]["available"]),
        "pdf_export": bool(libs["matplotlib"]["available"]),
        "eps_export": bool(libs["matplotlib"]["available"]),
        "eps_transparency": False,
        "pdf_transparency": bool(libs["matplotlib"]["available"]),
        "font_embedding_pdf": bool(libs["matplotlib"]["available"]),
        "font_embedding_eps": bool(libs["matplotlib"]["available"]),
        "cmyk_icc_profile": icc,
        "ghostscript": bool(tools.get("gs") or tools.get("gswin64c")),
    }
    info = {
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "libraries": libs,
        "tools": tools,
        "capabilities": caps,
        "checked_at": now_iso(),
    }
    _PROBE_CACHE = info
    return copy.deepcopy(info)


# ---------------------------------------------------------------------------
# TIFF measurement (raw IFD parser + optional Pillow)
# ---------------------------------------------------------------------------

_TIFF_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4,
                    10: 8, 11: 4, 12: 8, 13: 4, 16: 8, 17: 8, 18: 8}
_TIFF_TYPE_FMT = {1: "B", 2: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h",
                  9: "i", 11: "f", 12: "d", 13: "I", 16: "Q", 17: "q", 18: "Q"}
_TIFF_COMPRESSION = {
    1: "NONE", 2: "CCITT", 3: "CCITT", 4: "CCITT", 5: "LZW", 6: "JPEG",
    7: "JPEG", 8: "DEFLATE", 32773: "PACKBITS", 32946: "DEFLATE",
    34712: "JPEG2000", 50000: "ZSTD", 50001: "WEBP",
}


def parse_tiff_tags(data):
    """Parse the first IFD of a classic or BigTIFF file (no pixel data)."""
    if len(data) < 8:
        raise ValueError("file shorter than a TIFF header")
    bom = data[:2]
    if bom == b"II":
        endian = "<"
    elif bom == b"MM":
        endian = ">"
    else:
        raise ValueError("missing TIFF byte-order marker")
    version = struct.unpack(endian + "H", data[2:4])[0]
    if version == 42:
        big = False
        ifd_off = struct.unpack(endian + "I", data[4:8])[0]
    elif version == 43:
        big = True
        if len(data) < 16:
            raise ValueError("truncated BigTIFF header")
        ifd_off = struct.unpack(endian + "Q", data[8:16])[0]
    else:
        raise ValueError("not a TIFF file (magic %d)" % version)
    if ifd_off < 8 or ifd_off >= len(data):
        raise ValueError("IFD offset out of range")

    entries = []
    if big:
        count = struct.unpack(endian + "Q", data[ifd_off:ifd_off + 8])[0]
        off = ifd_off + 8
        for _ in range(int(count)):
            tag, typ, cnt = struct.unpack(endian + "HHQ", data[off:off + 12])
            raw = data[off + 12:off + 20]
            entries.append((tag, typ, cnt, raw, 8))
            off += 20
            if off > len(data):
                break
    else:
        count = struct.unpack(endian + "H", data[ifd_off:ifd_off + 2])[0]
        off = ifd_off + 2
        for _ in range(int(count)):
            tag, typ, cnt = struct.unpack(endian + "HHI", data[off:off + 8])
            raw = data[off + 8:off + 12]
            entries.append((tag, typ, cnt, raw, 4))
            off += 12
            if off > len(data):
                break

    def values(tag, typ, cnt, raw, inline):
        if typ in (5, 10):
            total = 8 * cnt
        else:
            size = _TIFF_TYPE_SIZES.get(typ)
            if size is None:
                return None
            total = size * cnt
        if total <= inline:
            buf = raw[:total]
        else:
            off2 = struct.unpack(endian + ("Q" if big else "I"), raw)[0]
            buf = data[off2:off2 + total]
        if len(buf) < total:
            return None
        if typ in (5, 10):
            fmt = "I" if typ == 5 else "i"
            nums = struct.unpack(endian + fmt * (2 * cnt), buf)
            return [(nums[2 * i], nums[2 * i + 1]) for i in range(cnt)]
        fmt = _TIFF_TYPE_FMT.get(typ)
        if fmt is None:
            return None
        return list(struct.unpack(endian + fmt * cnt, buf))

    tags = {}
    for tag, typ, cnt, raw, inline in entries:
        try:
            tags[tag] = values(tag, typ, cnt, raw, inline)
        except Exception:
            tags[tag] = None
    return tags


def _tag_scalar(tags, tag):
    v = tags.get(tag)
    if isinstance(v, list) and v:
        return v[0]
    if isinstance(v, (int, float)):
        return v
    return None


def _tiff_tags_summary(tags):
    info = {"width": None, "height": None, "compression": None,
            "color_mode": None, "has_alpha": False, "dpi": None, "x_dpi": None,
            "y_dpi": None, "bits_per_sample": None, "samples_per_pixel": None,
            "photometric": None, "extra_samples": None, "resolution_unit": None}
    width = _tag_scalar(tags, 256)
    height = _tag_scalar(tags, 257)
    if isinstance(width, (int, float)):
        info["width"] = int(width)
    if isinstance(height, (int, float)):
        info["height"] = int(height)
    comp = _tag_scalar(tags, 259)
    if isinstance(comp, (int, float)):
        info["compression"] = _TIFF_COMPRESSION.get(int(comp), "UNKNOWN(%d)" % int(comp))
    photo = _tag_scalar(tags, 262)
    if isinstance(photo, (int, float)):
        info["photometric"] = int(photo)
    spp = _tag_scalar(tags, 277)
    if isinstance(spp, (int, float)):
        info["samples_per_pixel"] = int(spp)
    bits = tags.get(258)
    if isinstance(bits, list):
        info["bits_per_sample"] = [int(x) for x in bits if isinstance(x, (int, float))]
    extra = tags.get(338)
    if isinstance(extra, list):
        info["extra_samples"] = [int(x) for x in extra if isinstance(x, (int, float))]
    elif isinstance(extra, (int, float)):
        info["extra_samples"] = [int(extra)]

    photo_i = info["photometric"]
    spp_i = info["samples_per_pixel"] or (len(info["bits_per_sample"] or []) or None)
    extra_i = info["extra_samples"] or []
    if photo_i == 2:
        info["color_mode"] = "RGB"
        if (spp_i and spp_i >= 4) or extra_i:
            info["has_alpha"] = True
    elif photo_i in (0, 1):
        info["color_mode"] = "GRAYSCALE"
        if (spp_i and spp_i >= 2) or extra_i:
            info["has_alpha"] = True
    elif photo_i == 5:
        info["color_mode"] = "CMYK"
        if (spp_i and spp_i >= 5) or extra_i:
            info["has_alpha"] = True
    elif photo_i == 3:
        info["color_mode"] = "PALETTE"
        if extra_i:
            info["has_alpha"] = True
    elif photo_i == 4:
        info["color_mode"] = "GRAYSCALE"
    elif photo_i == 6:
        info["color_mode"] = "YCbCr"
    elif photo_i == 8:
        info["color_mode"] = "CIELAB"

    def rat(tag):
        v = tags.get(tag)
        if isinstance(v, list) and v and isinstance(v[0], (tuple, list)) and len(v[0]) == 2:
            num, den = v[0]
            if den:
                return float(num) / float(den)
        return None

    xd, yd = rat(282), rat(283)
    unit = _tag_scalar(tags, 296)
    info["resolution_unit"] = int(unit) if isinstance(unit, (int, float)) else None
    if xd and yd:
        if info["resolution_unit"] == 3:  # centimetres
            xd, yd = xd * 2.54, yd * 2.54
        info["x_dpi"], info["y_dpi"] = xd, yd
        info["dpi"] = xd if abs(xd - yd) < 0.01 else [xd, yd]
    return info


def _pil_base_mode(mode):
    mode = str(mode)
    if mode in ("RGB", "RGBA"):
        return "RGB"
    if mode in ("CMYK",):
        return "CMYK"
    if mode in ("L", "LA", "1", "I", "F", "I;16", "I;16B", "I;16L", "I;16N"):
        return "GRAYSCALE"
    if mode in ("P", "PA"):
        return "PALETTE"
    if mode == "YCbCr":
        return "YCbCr"
    return mode


def _measure_tiff(path, data, notes, methods):
    m = {"format": "TIFF", "readable": False, "physical_size_inches": None,
         "dpi": None, "color_mode": None, "compression": None,
         "font_embedded": None, "transparency": None, "info": {}}
    raw_ok = False
    raw = {}
    try:
        tags = parse_tiff_tags(data)
        raw = _tiff_tags_summary(tags)
        raw_ok = True
        methods.append("raw TIFF IFD parser (stdlib)")
    except Exception as exc:
        notes.append("raw TIFF IFD parser could not read file: %s" % exc)
    if raw_ok:
        m["info"].update({
            "width": raw.get("width"), "height": raw.get("height"),
            "bits_per_sample": raw.get("bits_per_sample"),
            "samples_per_pixel": raw.get("samples_per_pixel"),
            "photometric": raw.get("photometric"),
            "extra_samples": raw.get("extra_samples"),
        })
        m["color_mode"] = raw.get("color_mode")
        m["compression"] = raw.get("compression")
        m["dpi"] = raw.get("dpi")
        if raw.get("dpi") is not None:
            m["info"]["dpi_x"] = _round(raw.get("x_dpi"), 3)
            m["info"]["dpi_y"] = _round(raw.get("y_dpi"), 3)
        if raw.get("width") and raw.get("height") and raw.get("dpi") is not None:
            if isinstance(raw["dpi"], list):
                dpi_x = raw.get("x_dpi")
                dpi_y = raw.get("y_dpi")
            else:
                dpi_x = dpi_y = raw["dpi"]
            if dpi_x and dpi_y:
                m["physical_size_inches"] = [_round(raw["width"] / dpi_x, 4),
                                             _round(raw["height"] / dpi_y, 4)]
        m["transparency"] = bool(raw.get("has_alpha"))

    pil_ok = False
    pil_alpha_range = None
    try:
        from PIL import Image
        try:
            im = Image.open(str(path))
            im.load()
            pil_ok = True
            methods.append("Pillow " + str(getattr(Image, "__version__", "unknown")))
            base = _pil_base_mode(im.mode)
            if base and base != "UNKNOWN":
                m["color_mode"] = base
            elif m["color_mode"] is None:
                m["color_mode"] = base
            m["info"]["pixel_size"] = [int(im.size[0]), int(im.size[1])]
            m["info"]["pil_mode"] = im.mode
            if m["color_mode"] is not None and m["color_mode"] in ("RGB", "GRAYSCALE", "CMYK"):
                pass
            has_alpha = im.mode in ("RGBA", "LA", "PA", "RGBa", "La")
            if has_alpha or "transparency" in im.info:
                try:
                    rgba = im.convert("RGBA")
                    alpha = rgba.getchannel("A")
                    alpha_range = alpha.getextrema()
                    pil_alpha_range = alpha_range
                    m["transparency"] = bool(alpha_range[0] < 255)
                    m["info"]["alpha_min_max"] = [int(alpha_range[0]), int(alpha_range[1])]
                except Exception:
                    m["transparency"] = True
                    notes.append("could not inspect TIFF alpha pixel range; "
                                 "alpha channel presence used instead")
            else:
                m["transparency"] = False
            try:
                gray = im.convert("L")
                ext = gray.getextrema()
                m["info"]["nonblank"] = bool(ext[0] != ext[1])
            except Exception:
                pass
            if im.size and m["dpi"] is None:
                dpi_info = im.info.get("dpi")
                if dpi_info:
                    d = dpi_info[0] if isinstance(dpi_info, (tuple, list)) else dpi_info
                    try:
                        m["dpi"] = float(d)
                    except (TypeError, ValueError):
                        pass
        finally:
            try:
                im.close()
            except Exception:
                pass
    except ImportError:
        notes.append("Pillow not available: TIFF decoded from raw tags only; "
                     "pixel-level checks (alpha range / nonblank) skipped")
    except Exception as exc:
        notes.append("Pillow could not decode TIFF: %s" % exc)

    m["readable"] = bool(raw_ok or pil_ok)
    if m["transparency"] is None:
        m["transparency"] = None
    if m["transparency"] is True and pil_alpha_range is None and pil_ok:
        pass
    m["info"]["tags_parsed"] = bool(raw_ok)
    m["info"]["pixels_decoded"] = bool(pil_ok)
    return m


# ---------------------------------------------------------------------------
# PDF measurement (pypdf + raw fallback)
# ---------------------------------------------------------------------------

_OBJ_HEAD_RE = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")


def _pdf_objects(data):
    objs = {}
    for m in _OBJ_HEAD_RE.finditer(data):
        num = int(m.group(1))
        start = m.end()
        end = data.find(b"endobj", start)
        if end < 0:
            end = len(data)
        body = data[start:end]
        stream_at = re.search(rb"stream\r?\n", body)
        dict_part = body
        stream_bytes = b""
        if stream_at:
            dict_part = body[:stream_at.start()]
            send = body.rfind(b"endstream")
            if send < 0:
                send = len(body)
            stream_bytes = body[stream_at.end():send]
            # only strip the EOL that belongs to the stream delimiters
            if stream_bytes.endswith(b"\r\n"):
                stream_bytes = stream_bytes[:-2]
            elif stream_bytes.endswith(b"\n") or stream_bytes.endswith(b"\r"):
                stream_bytes = stream_bytes[:-1]
        objs[num] = {"dict": dict_part, "stream": stream_bytes, "body": body}
    return objs


def _decode_pdf_stream(obj):
    raw = obj.get("stream") or b""
    d = obj.get("dict") or b""
    if b"/FlateDecode" in d:
        for attempt in (raw, raw + b"\n", raw.rstrip(b"\r\n")):
            try:
                return zlib.decompress(attempt)
            except Exception:
                continue
        try:
            dec = zlib.decompressobj()
            return dec.decompress(raw)
        except Exception:
            return None
    return raw


def _pdf_stream_dicts(data):
    out = []
    for m in re.finditer(rb"stream\r?\n", data):
        # find the dictionary preceding this stream
        prev = data[max(0, m.start() - 3000):m.start()]
        dstart = prev.rfind(b"<<")
        d = prev[dstart:] if dstart >= 0 else prev
        send = data.find(b"endstream", m.end())
        if send < 0:
            continue
        raw = data[m.end():send]
        out.append((d, raw))
    return out


def _pdf_content_candidates(data, objs=None):
    """Return decoded content-stream candidates (largest / content-like first)."""
    if objs is None:
        objs = _pdf_objects(data)
    cands = []
    for num, obj in objs.items():
        d = obj["dict"]
        if not obj["stream"]:
            continue
        if any(k in d for k in (b"/Length1", b"/Length2", b"/Length3",
                                b"/Subtype /Image", b"/Subtype/Image",
                                b"/Subtype /Type1C", b"/Subtype/Type1",
                                b"/Subtype /TrueType", b"/Subtype /CIDFontType",
                                b"/FontFile")):
            continue
        dec = _decode_pdf_stream(obj)
        if not dec:
            continue
        if dec[:4] in (b"\x00\x01\x00\x00", b"OTTO") or dec[:5] == b"true":
            continue
        score = 0
        if b" m" in dec or b"\nm" in dec or b"re\n" in dec or b"re " in dec:
            score += 2
        if b"BT" in dec:
            score += 1
        if b" Tf" in dec:
            score += 1
        if b"/Device" in dec:
            score += 1
        if b"Tj" in dec or b"TJ" in dec:
            score += 1
        if score >= 2:
            cands.append((score, len(dec), dec))
    if not cands:
        # last resort: include every decompressible stream that looks textual
        for num, obj in objs.items():
            if not obj["stream"]:
                continue
            dec = _decode_pdf_stream(obj)
            if dec and (b"BT" in dec or b" m" in dec):
                cands.append((1, len(dec), dec))
    cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [c[2] for c in cands]


def _pdf_bg_transparent(content):
    if not content:
        return None
    m = re.search(rb"\bh\s*(?:\r?\n)?\s*(f\*|f|B\*|B|b\*|b|n)\b", content)
    if m:
        return m.group(1) == b"n"
    return None


def _pdf_color_mode(content):
    if not content:
        return None
    has_rgb = (b"/DeviceRGB" in content or
               re.search(rb"(?:^|\s)[\d.]+\s+[\d.]+\s+[\d.]+\s+(?:rg|RG)\b", content) is not None)
    has_cmyk = (b"/DeviceCMYK" in content or
                re.search(rb"(?:^|\s)[\d.]+\s+[\d.]+\s+[\d.]+\s+[\d.]+\s+(?:k|K)\b", content) is not None)
    has_gray = (b"/DeviceGray" in content or
                re.search(rb"(?:^|\s)[\d.]+\s+(?:g|G)\b", content) is not None)
    if has_cmyk and has_rgb:
        return "RGB+CMYK"
    if has_cmyk:
        return "CMYK"
    if has_rgb:
        return "RGB"
    if has_gray:
        return "GRAYSCALE"
    return None


def _strip_subset_font(name):
    s = str(name).lstrip("/")
    if re.match(r"^[A-Z]{6}\+", s):
        s = s.split("+", 1)[1]
    return s


def _pypdf_font_embedded(font):
    desc = None
    try:
        desc = font.get("/FontDescriptor")
        if desc is None:
            df = font.get("/DescendantFonts")
            if df:
                d0 = df[0].get_object() if hasattr(df[0], "get_object") else df[0]
                desc = d0.get("/FontDescriptor")
    except Exception:
        return False
    if desc is None:
        return False
    try:
        d = desc.get_object() if hasattr(desc, "get_object") else desc
        return any(k in d for k in ("/FontFile", "/FontFile2", "/FontFile3"))
    except Exception:
        return False


def _pypdf_fonts(reader):
    out = []
    for page in reader.pages:
        try:
            res = page.get("/Resources")
            if res is None:
                continue
            fonts = res.get("/Font")
            if not fonts:
                continue
            for _, fo in fonts.items():
                f = fo.get_object() if hasattr(fo, "get_object") else fo
                subtype = str(f.get("/Subtype", "?"))
                base = str(f.get("/BaseFont", "?"))
                out.append({
                    "name": _strip_subset_font(base),
                    "subtype": subtype,
                    "embedded": bool(_pypdf_font_embedded(f)),
                })
        except Exception:
            continue
    return out


def _raw_font_embedded(objs, font_dict):
    def ref_after(key):
        m = re.search(key + rb"\s+(\d+)\s+\d+\s+R", font_dict)
        if m:
            return int(m.group(1))
        m = re.search(key + rb"\s*\[\s*(\d+)\s+\d+\s+R", font_dict)
        if m:
            return int(m.group(1))
        return None

    desc_num = ref_after(rb"/FontDescriptor")
    if desc_num is None:
        desc_num = ref_after(rb"/DescendantFonts")
        if desc_num is not None and desc_num in objs:
            d0 = objs[desc_num]["dict"]
            m = re.search(rb"/FontDescriptor\s+(\d+)\s+\d+\s+R", d0)
            if m:
                desc_num = int(m.group(1))
            else:
                return False
    if desc_num is None or desc_num not in objs:
        return False
    d = objs[desc_num]["dict"]
    return any(k in d for k in (b"/FontFile", b"/FontFile2", b"/FontFile3"))


def _raw_pdf_fonts(objs):
    out = []
    seen = set()
    for num, obj in objs.items():
        d = obj["dict"]
        if not re.search(rb"/Type\s*/Font\b", d):
            continue
        m = re.search(rb"/Subtype\s*/([A-Za-z0-9]+)", d)
        subtype = ("/" + m.group(1).decode("latin-1")) if m else "?"
        m = re.search(rb"/BaseFont\s*/([^\s/<>()\[\]]+)", d)
        base = m.group(1).decode("latin-1") if m else "?"
        name = _strip_subset_font(base)
        key = (name, subtype)
        if key in seen:
            continue
        seen.add(key)
        embedded = bool(_raw_font_embedded(objs, d))
        out.append({"name": name, "subtype": subtype, "embedded": embedded})
    return out


def _pdf_image_map_from_raw(objs):
    """Map PDF image XObject resource names (e.g. I1) to (width_px, height_px)."""
    refs = {}
    for obj in objs.values():
        d = obj.get("dict") or b""
        for mm in re.finditer(rb"/XObject\s*<<(.*?)>>", d, re.S):
            for nm, num in re.findall(
                    rb"/([A-Za-z0-9_.+-]+)\s+(\d+)\s+\d+\s+R", mm.group(1)):
                refs[nm.decode("latin-1")] = int(num)
        for mm in re.finditer(rb"/XObject\s+(\d+)\s+\d+\s+R", d):
            target = objs.get(int(mm.group(1)))
            if target:
                td = target.get("dict") or b""
                for nm, num in re.findall(
                        rb"/([A-Za-z0-9_.+-]+)\s+(\d+)\s+\d+\s+R", td):
                    refs[nm.decode("latin-1")] = int(num)
    out = {}
    for name, num in refs.items():
        target = objs.get(num)
        if target and re.search(rb"/Subtype\s*/Image\b", target.get("dict") or b""):
            wm = re.search(rb"/Width\s+(\d+)", target["dict"])
            hm = re.search(rb"/Height\s+(\d+)", target["dict"])
            if wm and hm:
                out[name] = (int(wm.group(1)), int(hm.group(1)))
    if not out:
        # fallback: if there is exactly one image object in the file, use it
        images = [(o.get("dict") or b"") for o in objs.values()
                  if re.search(rb"/Subtype\s*/Image\b", o.get("dict") or b"")]
        if len(images) == 1:
            wm = re.search(rb"/Width\s+(\d+)", images[0])
            hm = re.search(rb"/Height\s+(\d+)", images[0])
            if wm and hm:
                out["*"] = (int(wm.group(1)), int(hm.group(1)))
    return out


def _pdf_effective_image_dpi(content, image_map):
    """Effective resolution of placed raster images in a PDF content stream."""
    if not content or not image_map:
        return []
    num = rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
    pat = re.compile(
        b"(" + num + b")\\s+(" + num + b")\\s+(" + num + b")\\s+(" + num +
        b")\\s+(" + num + b")\\s+(" + num + b")\\s+cm\\s*/([A-Za-z0-9_.+-]+)\\s+Do\\b")
    results = []
    for match in pat.finditer(content):
        try:
            a, b, c, d, e, f = [float(match.group(i)) for i in range(1, 7)]
        except ValueError:
            continue
        name = match.group(7).decode("latin-1")
        dims = image_map.get(name)
        if dims is None and "*" in image_map:
            dims = image_map["*"]
        if dims is None:
            continue
        w_pt = math.hypot(a, b)
        h_pt = math.hypot(c, d)
        if w_pt <= 0 or h_pt <= 0:
            continue
        w_px, h_px = dims
        results.append({
            "name": name,
            "pixel_size": [int(w_px), int(h_px)],
            "display_pt": [_round(w_pt, 3), _round(h_pt, 3)],
            "effective_dpi": [_round(w_px / (w_pt / 72.0), 2),
                              _round(h_px / (h_pt / 72.0), 2)],
        })
    return results


def _measure_pdf(path, data, notes, methods):
    m = {"format": "PDF", "readable": False, "physical_size_inches": None,
         "dpi": None, "color_mode": None, "compression": None,
         "font_embedded": None, "transparency": None, "info": {}}
    head = data[:1024]
    has_header = b"%PDF-" in head
    has_eof = b"%%EOF" in data[-2048:]
    m["info"]["header_ok"] = bool(has_header)
    m["info"]["eof_ok"] = bool(has_eof)
    m["info"]["pdf_version"] = None
    if has_header:
        mm = re.search(rb"%PDF-(\d\.\d)", head)
        if mm:
            m["info"]["pdf_version"] = mm.group(1).decode("latin-1")

    content = None
    fonts = None
    pages = None
    images = None
    image_map = {}
    reader = None
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        pages = len(reader.pages)
        if pages:
            page = reader.pages[0]
            try:
                mb = page.mediabox
                w_pt = float(mb.width)
                h_pt = float(mb.height)
                # MediaBox coordinates may have a non-zero origin; width/height
                # are already the extent in pypdf.
                if w_pt > 0 and h_pt > 0:
                    m["physical_size_inches"] = [_round(w_pt / 72.0, 4),
                                                 _round(h_pt / 72.0, 4)]
                    m["info"]["mediabox_pt"] = [_round(w_pt, 3), _round(h_pt, 3)]
            except Exception as exc:
                notes.append("pypdf MediaBox read failed: %s" % exc)
            try:
                cont = page.get_contents()
                if cont is not None:
                    content = cont.get_data()
            except Exception:
                content = None
            try:
                res = page.get("/Resources")
                if res is not None:
                    xo = res.get("/XObject")
                    if xo:
                        count = 0
                        for name, ref in xo.items():
                            try:
                                ob = ref.get_object()
                                if str(ob.get("/Subtype", "")) == "/Image":
                                    count += 1
                                    try:
                                        image_map[str(name).lstrip("/")] = (
                                            int(ob.get("/Width")), int(ob.get("/Height")))
                                    except Exception:
                                        pass
                            except Exception:
                                continue
                        images = count
            except Exception:
                pass
        fonts = _pypdf_fonts(reader)
        methods.append("pypdf " + str(getattr(__import__("pypdf"), "__version__", "unknown")))
    except ImportError:
        notes.append("pypdf not available: PDF parsed by raw object/stream fallback")
    except Exception as exc:
        notes.append("pypdf could not parse PDF (%s); using raw fallback" % exc)

    objs = None
    if m["physical_size_inches"] is None:
        try:
            objs = _pdf_objects(data) if objs is None else objs
            boxes = re.findall(rb"/MediaBox\s*\[\s*([-+0-9.eE]+)\s+([-+0-9.eE]+)\s+"
                               rb"([-+0-9.eE]+)\s+([-+0-9.eE]+)\s*\]", data)
            if boxes:
                x0, y0, x1, y1 = [float(x) for x in boxes[0]]
                w_pt, h_pt = abs(x1 - x0), abs(y1 - y0)
                if w_pt > 0 and h_pt > 0:
                    m["physical_size_inches"] = [_round(w_pt / 72.0, 4),
                                                 _round(h_pt / 72.0, 4)]
                    m["info"]["mediabox_pt"] = [_round(w_pt, 3), _round(h_pt, 3)]
                    methods.append("raw PDF MediaBox regex")
        except Exception as exc:
            notes.append("raw PDF MediaBox parse failed: %s" % exc)

    if content is None:
        objs = _pdf_objects(data) if objs is None else objs
        cands = _pdf_content_candidates(data, objs)
        if cands:
            content = cands[0]
            methods.append("raw PDF stream parser")
        else:
            notes.append("no readable PDF content stream found")

    if fonts is None:
        objs = _pdf_objects(data) if objs is None else objs
        fonts = _raw_pdf_fonts(objs)
        methods.append("raw PDF font scan")

    if pages is None:
        try:
            objs = _pdf_objects(data) if objs is None else objs
            page_objs = [o for o in objs.values()
                         if re.search(rb"/Type\s*/Page\b", o["dict"])]
            pages = len(page_objs)
        except Exception:
            pages = None

    if not image_map:
        try:
            objs = _pdf_objects(data) if objs is None else objs
            image_map = _pdf_image_map_from_raw(objs)
            if image_map:
                methods.append("raw PDF XObject image map")
        except Exception:
            pass
    image_dpi = _pdf_effective_image_dpi(content, image_map)
    if image_dpi:
        methods.append("PDF image placement (cm + Do) effective DPI")

    if images is None:
        raw_count = len(re.findall(rb"/Subtype\s*/Image\b", data))
        images = raw_count
        if image_map and "*" not in image_map:
            images = max(images, len(image_map))

    m["info"]["pages"] = pages
    m["info"]["images"] = images
    m["info"]["image_dpi"] = image_dpi
    m["info"]["fonts"] = fonts
    if fonts:
        m["font_embedded"] = all(f.get("embedded") for f in fonts)
    else:
        m["font_embedded"] = True
        notes.append("PDF contains no font objects (no text); font_embedded "
                     "treated as not applicable / satisfied")
    m["info"]["font_count"] = len(fonts) if fonts is not None else None
    m["info"]["type3_fonts"] = [f["name"] for f in (fonts or [])
                                if "Type3" in str(f.get("subtype", ""))]

    content_mode = _pdf_color_mode(content)
    m["color_mode"] = content_mode
    if content_mode is None:
        notes.append("PDF color mode could not be inferred from content stream")
    bg_trans = _pdf_bg_transparent(content)
    m["transparency"] = bg_trans
    if bg_trans is None:
        notes.append("PDF background transparency could not be inferred from content stream")

    flate = data.count(b"/FlateDecode")
    has_stream = b"stream" in data
    if flate:
        m["compression"] = "DEFLATE"
    elif has_stream:
        m["compression"] = "NONE"
    else:
        m["compression"] = None

    m["readable"] = bool(has_header and has_eof and
                         (m["physical_size_inches"] is not None or pages))
    if not m["readable"]:
        notes.append("PDF structural readability check failed "
                     "(header/eof/pages/MediaBox)")
    return m


# ---------------------------------------------------------------------------
# EPS measurement
# ---------------------------------------------------------------------------

def eps_image_op_count(text):
    """Count PostScript image operators, ignoring comment lines."""
    count = 0
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("%"):
            continue
        if re.search(r"\b(?:colorimage|image)\b", s):
            count += 1
    return count


def _measure_eps(path, data, notes, methods):
    m = {"format": "EPS", "readable": False, "physical_size_inches": None,
         "dpi": None, "color_mode": None, "compression": "NONE",
         "font_embedded": None, "transparency": False, "info": {}}
    text = data.decode("latin-1", errors="replace")
    header_ok = text.lstrip().startswith("%!PS")
    epsf = "EPSF" in text[:2048]
    m["info"]["header_ok"] = bool(header_ok)
    m["info"]["epsf_marker"] = bool(epsf)
    methods.append("EPS PostScript text parser (stdlib)")

    w_in = h_in = None
    for pattern in (r"%%HiResBoundingBox:\s*([-+0-9.]+)\s+([-+0-9.]+)\s+"
                    r"([-+0-9.]+)\s+([-+0-9.]+)",
                    r"%%BoundingBox:\s*([-+0-9.]+)\s+([-+0-9.]+)\s+"
                    r"([-+0-9.]+)\s+([-+0-9.]+)"):
        mm = re.search(pattern, text)
        if mm:
            x0, y0, x1, y1 = [float(x) for x in mm.groups()]
            w_pt, h_pt = abs(x1 - x0), abs(y1 - y0)
            if w_pt > 0 and h_pt > 0:
                w_in, h_in = w_pt / 72.0, h_pt / 72.0
                m["info"]["bounding_box_pt"] = [_round(w_pt, 3), _round(h_pt, 3)]
                m["info"]["bbox_source"] = pattern.split(":")[0].lstrip("%")
                break
    if w_in and h_in:
        m["physical_size_inches"] = [_round(w_in, 4), _round(h_in, 4)]
    else:
        notes.append("EPS BoundingBox not found")

    n_rgb = len(re.findall(r"(?m)^\s*[-+0-9.eE]+\s+[-+0-9.eE]+\s+[-+0-9.eE]+\s+setrgbcolor\b", text))
    n_cmyk = len(re.findall(r"(?m)^\s*(?:[-+0-9.eE]+\s+){4}setcmykcolor\b", text))
    n_gray = len(re.findall(r"(?m)^\s*[-+0-9.eE]+\s+setgray\b", text))
    m["info"]["color_ops"] = {"rgb": n_rgb, "cmyk": n_cmyk, "gray": n_gray}
    if n_cmyk and not n_rgb:
        m["color_mode"] = "CMYK"
    elif n_cmyk and n_rgb:
        m["color_mode"] = "RGB+CMYK"
    elif n_rgb:
        m["color_mode"] = "RGB"
    elif n_gray:
        m["color_mode"] = "GRAYSCALE"
    else:
        notes.append("no EPS colour operators found")

    includes = re.findall(r"%%IncludeResource:\s*font[^\r\n]*", text)
    font_types = re.findall(r"/FontType\s+(\d+)", text)
    font_names = re.findall(r"/FontName\s*/([^\s]+)", text)
    has_sfnts = "/sfnts" in text
    has_charprocs = "/CharProcs" in text
    uses_text = bool(re.search(r"\b(?:glyphshow|show)\b", text))
    m["info"]["fonts"] = {
        "font_types": font_types,
        "font_names": [_strip_subset_font(n) for n in font_names],
        "include_resource_count": len(includes),
        "has_sfnts": bool(has_sfnts),
        "has_charprocs": bool(has_charprocs),
        "uses_text_operators": uses_text,
    }
    if includes:
        m["font_embedded"] = False
        notes.append("EPS references non-embedded PostScript fonts "
                     "(%%IncludeResource: font)")
    elif font_types:
        m["font_embedded"] = True
        if "42" in font_types and has_sfnts:
            m["info"]["font_embedding"] = "TrueType (Type 42 / sfnts)"
        elif "3" in font_types and has_charprocs:
            m["info"]["font_embedding"] = "Type 3 glyph procedures"
        else:
            m["info"]["font_embedding"] = "font definitions present"
    elif not uses_text:
        m["font_embedded"] = True
        notes.append("EPS has no text/font resources; font_embedded treated as "
                     "not applicable / satisfied")
    else:
        m["font_embedded"] = False
        notes.append("EPS uses text operators but no embedded font definitions found")

    images = eps_image_op_count(text)
    m["info"]["images"] = images
    m["info"]["uses_text"] = uses_text
    # EPS/PostScript has no alpha channel concept
    m["transparency"] = False
    m["info"]["transparency_supported"] = False
    m["info"]["has_showpage"] = bool(re.search(r"\bshowpage\b", text))
    m["info"]["has_eof"] = bool(re.search(r"%%EOF", text) or re.search(r"\bend\b\s*$", text.strip()))
    m["readable"] = bool(header_ok and w_in and h_in)
    return m


# ---------------------------------------------------------------------------
# dispatch + preflight
# ---------------------------------------------------------------------------

def sniff_format(data, filename=None):
    head = data[:1024]
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "TIFF"
    if b"%PDF-" in head[:64]:
        return "PDF"
    if head.lstrip()[:2] == b"%!" and (b"EPSF" in head or b"PS-Adobe" in head):
        return "EPS"
    ext = ""
    if filename:
        ext = Path(str(filename)).suffix.lower().lstrip(".")
        ext = {"tif": "tiff"}.get(ext, ext)
    if ext in ("tiff", "pdf", "eps"):
        return ext.upper()
    if head[:2] == b"%!":
        return "EPS"
    return "UNKNOWN"


def measure_file(path, expected_format=None):
    """Measure the actual exported file. Never fabricates values."""
    p = Path(str(path))
    notes = []
    methods = []
    result = {"path": str(p), "file_name": p.name, "exists": p.is_file(),
              "format": None, "format_expected": (expected_format or "").upper() or None,
              "size_bytes": None, "file_size_mb": None,
              "physical_size_inches": None, "dpi": None, "color_mode": None,
              "compression": None, "font_embedded": None, "transparency": None,
              "readable": False, "info": {}, "notes": notes, "methods": methods}
    if not p.is_file():
        notes.append("file does not exist: %s" % p)
        return result
    try:
        data = read_bytes(p)
    except Exception as exc:
        notes.append("cannot read file: %s" % exc)
        return result
    result["size_bytes"] = len(data)
    result["file_size_mb"] = _round(len(data) / float(MB), 4)
    fmt = sniff_format(data, p.name)
    result["format"] = fmt
    if fmt == "TIFF":
        sub = _measure_tiff(p, data, notes, methods)
    elif fmt == "PDF":
        sub = _measure_pdf(p, data, notes, methods)
    elif fmt == "EPS":
        sub = _measure_eps(p, data, notes, methods)
    else:
        notes.append("unrecognised file format; only size/readability measured")
        sub = {"format": "UNKNOWN", "readable": False, "physical_size_inches": None,
               "dpi": None, "color_mode": None, "compression": None,
               "font_embedded": None, "transparency": None, "info": {}}
    for k in ("format", "readable", "physical_size_inches", "dpi", "color_mode",
              "compression", "font_embedded", "transparency"):
        if k in sub:
            result[k] = sub[k]
    result["info"].update(sub.get("info") or {})
    if fmt == "TIFF":
        result["info"].setdefault("tags_parsed", sub.get("readable"))
    result["methods"] = methods
    return result


def _tol_size(req, meas):
    if not req or not meas:
        return False
    return all(abs(float(a) - float(b)) <= 0.01 * max(abs(float(b)), 0.01) + 1e-9
               for a, b in zip(meas, req))


def build_preflight(req, meas, applied=None, extra_notes=None):
    """Build the preflight.json object from requirements + measurements."""
    applied = applied or {}
    notes = []
    notes.extend(req.get("warnings") or [])
    notes.extend(meas.get("notes") or [])
    if extra_notes:
        notes.extend(extra_notes)
    if req.get("line_width") is not None:
        notes.append(
            "line_width=%s was applied via rcParams['lines.linewidth'] before "
            "rendering; it is not independently re-measured from the output file"
            % _fmt_num(req.get("line_width")))
    if req.get("font"):
        requested = ", ".join(req.get("font") or [])
        used = applied.get("fonts") or applied.get("font_resolved")
        if used:
            notes.append("font requested: %s; matplotlib font family chain used: %s"
                         % (requested, ", ".join(used)))
        else:
            notes.append("font requested: %s (see result.json applied settings)" % requested)
    req_fmt = (req.get("format") or "").upper()
    actual_fmt = meas.get("format")
    checks = []

    def add(metric, required, measured, passed, note=None):
        item = {"metric": metric, "required": required, "measured": measured,
                "pass": passed}
        if note:
            item["note"] = note
        checks.append(item)

    # format
    add("format", req_fmt or None, actual_fmt,
        bool(req_fmt and actual_fmt and req_fmt == actual_fmt))

    # dpi (raster only; vector resolution is not a raster DPI)
    if req.get("dpi") is not None:
        required_dpi = req["dpi"]
        if actual_fmt in ("PDF", "EPS"):
            imgs = (meas.get("info") or {}).get("images")
            if imgs == 0:
                add("dpi", required_dpi,
                    "N/A (vector; no embedded raster images)",
                    True,
                    "vector formats have no fixed raster resolution; the page is "
                    "resolution-independent and contains no raster images")
            else:
                img_dpi = (meas.get("info") or {}).get("image_dpi") or []
                values = []
                for item in img_dpi:
                    eff = item.get("effective_dpi") or []
                    if eff:
                        try:
                            values.append(min(float(x) for x in eff))
                        except (TypeError, ValueError):
                            pass
                if values:
                    low = min(values)
                    tol = max(0.5, 0.02 * float(required_dpi))
                    ok = low >= float(required_dpi) - tol
                    measured = _round(low, 2)
                    if len(values) > 1 and (max(values) - min(values)) > 0.5:
                        measured = [_round(v, 2) for v in values]
                    add("dpi", required_dpi, measured, ok,
                        "effective DPI of embedded raster images measured from the "
                        "placement matrix (cm ... Do); vector content is "
                        "resolution-independent; required >= %s dpi (2%% tolerance)"
                        % _fmt_num(required_dpi))
                else:
                    add("dpi", required_dpi, None, None,
                        "embedded raster images are present but their effective "
                        "DPI could not be measured from the file")
        else:
            m_dpi = meas.get("dpi")
            if isinstance(m_dpi, (list, tuple)):
                vals = list(m_dpi)
                ok = all(abs(float(v) - float(required_dpi)) <=
                         max(0.5, 0.005 * float(required_dpi)) for v in vals)
                add("dpi", required_dpi, [_round(v, 3) for v in vals], ok,
                    "x/y resolution tags differ")
            elif m_dpi is None:
                add("dpi", required_dpi, None, None, "DPI tags not found in file")
            else:
                ok = abs(float(m_dpi) - float(required_dpi)) <= max(
                    0.5, 0.005 * float(required_dpi))
                add("dpi", required_dpi, _round(m_dpi, 3), ok)

    # physical size (inches)
    if req.get("size_inches"):
        req_size = [round(float(x), 4) for x in req["size_inches"]]
        m_size = meas.get("physical_size_inches")
        if m_size is None:
            add("physical_size", req_size, None, None,
                "physical size could not be measured from the file")
        else:
            m_size_r = [_round(x, 4) for x in m_size]
            add("physical_size", req_size, m_size_r,
                _tol_size(req["size_inches"], m_size))

    # color mode
    if req.get("color_mode"):
        required_cm = req["color_mode"]
        measured_cm = meas.get("color_mode")
        if measured_cm is None:
            add("color_mode", required_cm, None, None,
                "colour mode could not be determined from the file")
        elif measured_cm == required_cm:
            add("color_mode", required_cm, measured_cm, True)
        elif actual_fmt in ("PDF", "EPS") and required_cm == "RGB" and measured_cm == "GRAYSCALE":
            add("color_mode", required_cm, measured_cm, True,
                "vector content uses only grayscale operators (no colour "
                "elements); accepted for an RGB requirement")
        else:
            note = None
            if actual_fmt in ("PDF", "EPS"):
                note = ("colour mode was inferred from vector content operators; "
                        "the file was not converted with Ghostscript/Adobe software")
            add("color_mode", required_cm, measured_cm, False, note)

    # compression
    if req.get("compression"):
        required_comp = req["compression"]
        measured_comp = meas.get("compression")
        if measured_comp is None:
            add("compression", required_comp, None, None,
                "compression method could not be determined")
        elif actual_fmt == "EPS":
            add("compression", required_comp, measured_comp,
                required_comp == "NONE",
                "EPS/PostScript is an uncompressed text format; no compression "
                "scheme applies")
        elif actual_fmt == "PDF":
            add("compression", required_comp, measured_comp,
                required_comp == measured_comp,
                "PDF stream compression detected from /FlateDecode entries")
        else:
            add("compression", required_comp, measured_comp,
                required_comp == measured_comp)

    # file size
    if req.get("max_file_size_mb"):
        limit = float(req["max_file_size_mb"])
        size_bytes = meas.get("size_bytes")
        if size_bytes is None:
            add("file_size_mb", "<=" + _fmt_num(limit), None, None,
                "file size could not be read")
        else:
            mb = size_bytes / float(MB)
            add("file_size_mb", "<=" + _fmt_num(limit), _round(mb, 4),
                mb <= limit + 1e-9,
                "1 MB = 1048576 bytes")

    # font embedding
    if req.get("font_embedded") is False:
        notes.append(
            "font_embedded=false was interpreted as 'no embedding requirement'; "
            "no font_embedded check was added")
    if req.get("font_embedded") is True:
        if actual_fmt == "TIFF":
            add("font_embedded", True, "N/A (rasterized text)", True,
                "TIFF stores pixels, not font objects; glyphs were rendered by "
                "the export pipeline and there is no font object to embed")
        else:
            measured_fe = meas.get("font_embedded")
            if measured_fe is None:
                add("font_embedded", True, None, None,
                    "font embedding could not be determined from the file")
            else:
                add("font_embedded", True, bool(measured_fe), bool(measured_fe))

    # transparency
    if req.get("transparency") is not None:
        required_tr = bool(req["transparency"])
        if actual_fmt == "EPS":
            add("transparency", required_tr, False, not required_tr,
                "EPS/PostScript has no alpha channel; the figure was exported "
                "opaque" if required_tr else
                "EPS/PostScript has no alpha channel; exported opaque")
        else:
            measured_tr = meas.get("transparency")
            if measured_tr is None:
                add("transparency", required_tr, None, None,
                    "transparency could not be determined from the file")
            else:
                add("transparency", required_tr, bool(measured_tr),
                    bool(measured_tr) == required_tr)

    # readability (always checked; not a configured requirement)
    add("readable", True, bool(meas.get("readable")), bool(meas.get("readable")))

    all_pass = all(c.get("pass") is True for c in checks)
    used_applied = dict(applied)
    if req.get("line_width") is not None and "line_width" not in used_applied:
        used_applied["line_width"] = req["line_width"]
    if req.get("font"):
        used_applied.setdefault("font_requested", req["font"])
    preflight = {
        "file": meas.get("file_name") or (req.get("file_name") or "").split("/")[-1],
        "checks": checks,
        "all_pass": all_pass,
        "notes": notes,
        "info": {
            "format": actual_fmt,
            "size_bytes": meas.get("size_bytes"),
            "file_size_mb": meas.get("file_size_mb"),
            "physical_size_inches": meas.get("physical_size_inches"),
            "dpi": meas.get("dpi"),
            "color_mode": meas.get("color_mode"),
            "compression": meas.get("compression"),
            "font_embedded": meas.get("font_embedded"),
            "transparency": meas.get("transparency"),
            "readable": meas.get("readable"),
            "methods": meas.get("methods") or [],
            "details": meas.get("info") or {},
        },
        "applied": used_applied,
        "required": normalized_requirements_public(req),
        "tool": {"name": TOOL_NAME, "version": VERSION},
        "generated_at": now_iso(),
    }
    return preflight


# ---------------------------------------------------------------------------
# output_contract helpers
# ---------------------------------------------------------------------------

def contract_field_names(contract):
    names = []

    def add(x):
        if isinstance(x, str) and x.strip():
            names.append(x.strip())

    if contract is None:
        return []
    if isinstance(contract, str):
        s = contract.strip()
        try:
            return contract_field_names(json.loads(s))
        except Exception:
            pass
        for n in re.findall(r"`([A-Za-z_][A-Za-z0-9_]*)`", s):
            add(n)
        if not names:
            for n in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*_[A-Za-z0-9_]+)\b", s):
                add(n)
        return list(dict.fromkeys(names))
    if isinstance(contract, list):
        for item in contract:
            if isinstance(item, str):
                add(item)
            elif isinstance(item, dict):
                for k in ("name", "field", "key", "id"):
                    if isinstance(item.get(k), str):
                        add(item[k])
                        break
        return list(dict.fromkeys(names))
    if isinstance(contract, dict):
        meta = {"description", "type", "version", "title", "required_flag",
                "required", "additionalproperties"}
        for key in ("fields", "properties", "schema", "output_contract",
                    "contract", "required_fields", "required"):
            val = contract.get(key)
            if isinstance(val, list):
                for item in val:
                    if isinstance(item, str):
                        add(item)
                    elif isinstance(item, dict):
                        for k in ("name", "field", "key", "id"):
                            if isinstance(item.get(k), str):
                                add(item[k])
                                break
            elif isinstance(val, dict):
                for k in val.keys():
                    add(k)
            if names:
                break
        if not names:
            for k in contract.keys():
                if k not in meta:
                    add(k)
        return list(dict.fromkeys(names))
    return []


def contract_field_schema(contract, name):
    if isinstance(contract, dict):
        for container in ("fields", "properties", "schema", "output_contract"):
            sub = contract.get(container)
            if isinstance(sub, dict) and isinstance(sub.get(name), dict):
                return sub[name]
            if isinstance(sub, list):
                for item in sub:
                    if isinstance(item, dict) and item.get("name") == name:
                        return item
        if isinstance(contract.get(name), dict):
            return contract[name]
    elif isinstance(contract, list):
        for item in contract:
            if isinstance(item, dict) and item.get("name") == name:
                return item
    return None


def _contract_value(name, base, schema):
    nk = norm_field_name(name)
    pre = base.get("preflight") or {}
    checks = pre.get("checks") or base.get("checks") or []
    meas = base.get("measured") or {}
    applied = base.get("applied") or {}
    filename = name.lower()
    plural = any(k in nk for k in ("list", "items", "array")) or filename.endswith("s")

    if nk in ("caseid", "案例编号", "案例id", "编号"):
        return base.get("case_id"), "case_id"
    if nk in ("status", "状态"):
        return base.get("status"), "status"
    if nk in ("allpass", "allpassed", "passed", "pass", "是否全部通过", "全部通过"):
        return base.get("all_pass"), "all_pass"
    if "preflight" in nk or "预检" in nk or "report" in nk or "报告" in nk:
        if any(k in nk for k in ("path", "file", "路径", "文件")) or "preflightpath" in nk:
            return base.get("preflight_path"), "preflight_path"
        if any(k in nk for k in ("summary", "摘要")):
            return base.get("summary"), "summary"
        if any(k in nk for k in ("check", "checks", "检查")):
            return checks, "preflight_checks"
        return pre, "preflight"
    if "uncertain" in nk or "limitation" in nk or "不确定" in nk or "限制" in nk or "风险" in nk:
        vals = base.get("uncertainty") or []
        if filename.endswith("notes") or "notes" in nk:
            return vals, "uncertainty_notes"
        return (vals if (plural or nk.endswith("s")) else (vals[0] if vals else None)), "uncertainty"
    if "note" in nk or "备注" in nk:
        return base.get("notes") or [], "notes"
    if "fail" in nk and ("check" in nk or "检查" in nk):
        failed = [c.get("metric") for c in checks if c.get("pass") is not True]
        if any(k in nk for k in ("count", "num", "number", "数量")):
            return len(failed), "failed_check_count"
        return failed, "failed_checks"
    if "check" in nk or "qa" in nk or "audit" in nk or "检查" in nk:
        return checks, "checks"
    if nk in ("metrics", "measured", "measurements", "测量", "实测"):
        return meas, "measured"
    if nk in ("tool", "version", "工具"):
        return base.get("tool"), "tool"
    if nk in ("elapsed", "elapsedsec", "runtime", "duration", "耗时"):
        return base.get("elapsed_sec"), "elapsed_sec"
    if nk in ("createdat", "timestamp", "time", "创建时间"):
        return base.get("created_at"), "created_at"
    if "filesize" in nk or "文件大小" in nk or "大小" in nk:
        if "limit" in nk or "max" in nk or "上限" in nk or "限制" in nk:
            return base.get("file_size_limit_mb"), "file_size_limit_mb"
        if "mb" in nk or "兆" in nk or filename.endswith("mb"):
            return meas.get("file_size_mb"), "file_size_mb"
        return meas.get("size_bytes"), "size_bytes"
    if nk in ("format", "fileformat", "文件格式", "格式"):
        return meas.get("format") or base.get("format"), "format"
    if nk in ("dpi", "resolution", "分辨率"):
        return meas.get("dpi"), "dpi"
    if ("physicalsize" in nk or "size" in nk or "尺寸" in nk) and not any(
            k in nk for k in ("file", "byte", "font", "文件")):
        return meas.get("physical_size_inches"), "physical_size"
    if ("colormode" in nk or "colorspace" in nk or "colourmode" in nk
            or "颜色模式" in nk or "色彩" in nk):
        return meas.get("color_mode"), "color_mode"
    if "compression" in nk or "压缩" in nk:
        return meas.get("compression"), "compression"
    if "font" in nk and ("embed" in nk or "嵌入" in nk):
        return meas.get("font_embedded"), "font_embedded"
    if "transparen" in nk or "alpha" in nk or "透明" in nk:
        return meas.get("transparency"), "transparency"
    if "linewidth" in nk or "线宽" in nk:
        return applied.get("line_width"), "line_width"
    if "summary" in nk or "摘要" in nk or "结论" in nk or nk in (
            "result", "results", "output", "outputsummary", "结果"):
        return base.get("summary"), "summary"
    if "method" in nk or "方法" in nk:
        return base.get("method"), "method"
    if "environment" in nk or nk == "env" or "环境" in nk:
        return base.get("environment"), "environment"
    if "applied" in nk or "应用" in nk or "设置" in nk:
        return applied, "applied"
    if "required" in nk or "requirement" in nk or "要求" in nk:
        return base.get("required"), "required"
    if "image" in nk or "render" in nk or "readable" in nk or "可读" in nk or "可渲染" in nk:
        return pre.get("info", {}).get("readable"), "readable"
    if any(k in nk for k in ("file", "path", "artifact", "figure", "artwork",
                             "output", "export", "文件", "路径", "图件", "导出")):
        if "result" in nk:
            return base.get("result_path", "result.json"), "result_path"
        plural = plural or any(k in nk for k in ("files", "paths", "artifacts", "outputs"))
        if plural or filename.endswith("s"):
            if any(k in nk for k in ("artifact", "output", "files")):
                return ([base.get("file_path"), base.get("preflight_path"),
                         base.get("result_path", "result.json")]
                        if base.get("file_path") else []), "all_output_paths"
            return [base.get("file_path")] if base.get("file_path") else [], "file_paths"
        return base.get("file_path") or base.get("file_name"), "file_path"
    return None, "fallback"


def fill_output_contract(result, contract):
    """Echo every output_contract field at the top level of result.json."""
    if contract is None:
        return result
    fields = contract_field_names(contract)
    if not fields:
        return result
    base = dict(result)
    mapping = {}
    available = sorted([k for k in result.keys() if not k.startswith("_")])
    for name in fields:
        schema = contract_field_schema(contract, name)
        val, how = _contract_value(name, base, schema)
        if how == "fallback":
            val = {"summary": base.get("summary"), "available_fields": available}
        typ = None
        if isinstance(schema, dict):
            typ = schema.get("type")
        try:
            if typ == "array" and not isinstance(val, list):
                val = [] if val is None else [val]
            elif typ == "object" and not isinstance(val, dict):
                val = {"value": val}
            elif typ == "string" and not isinstance(val, str):
                val = json.dumps(val, ensure_ascii=False) if val is not None else ""
            elif typ == "boolean":
                if isinstance(val, str):
                    b = _to_bool(val)
                    val = b if b is not None else bool(val)
                else:
                    val = bool(val)
            elif typ == "number" and val is not None:
                try:
                    val = float(val)
                except (TypeError, ValueError):
                    pass
            elif typ == "integer" and val is not None:
                try:
                    val = int(val)
                except (TypeError, ValueError):
                    pass
        except Exception:
            pass
        result[name] = val
        mapping[name] = how
    result["contract_fields"] = fields
    result["contract_fill"] = mapping
    return result


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

def _selftest_make_tiff(path, mode="RGB", compression="tiff_lzw", dpi=300,
                        size=(60, 40), alpha=False):
    from PIL import Image
    if mode == "CMYK":
        im = Image.new("CMYK", size, (0, 30, 80, 10))
    elif mode == "GRAYSCALE":
        im = Image.new("L", size, 200)
    else:
        im = Image.new("RGB", size, (200, 30, 40))
    if alpha and mode == "RGB":
        im = im.convert("RGBA")
        im.putalpha(128)
    im.save(str(path), format="TIFF", dpi=(dpi, dpi), compression=compression)
    return im


def self_test() -> int:
    passed = []
    skipped = []
    failed = []

    def check(name, fn):
        try:
            fn()
            passed.append(name)
        except AssertionError as exc:
            failed.append("%s: %s" % (name, exc))
        except Exception as exc:
            failed.append("%s: %s: %s" % (name, type(exc).__name__, exc))

    # 1. requirement normalisation (English)
    def t_norm_en():
        raw = {
            "file_name": "figure1.tif", "format": "TIFF", "dpi": 300,
            "physical_size": [3.5, 2.625], "color_mode": "CMYK",
            "compression": "LZW", "font": "Arial", "font_embedded": True,
            "transparency": False, "line_width": 1.5, "max_file_size_mb": 2,
            "case_id": "case-1", "output_contract": ["file_path", "status"],
        }
        r = normalize_requirements(raw)
        assert r["file_name"] == "figure1.tif"
        assert r["format"] == "tiff"
        assert r["dpi"] == 300
        assert abs(r["size_inches"][0] - 3.5) < 1e-9
        assert r["color_mode"] == "CMYK"
        assert r["compression"] == "LZW"
        assert r["font"] == ["Arial"]
        assert r["font_embedded"] is True
        assert r["transparency"] is False
        assert abs(r["line_width"] - 1.5) < 1e-9
        assert abs(r["max_file_size_mb"] - 2) < 1e-9
        assert r["case_id"] == "case-1"
        assert r["output_contract"] == ["file_path", "status"]
    check("normalize english flat config", t_norm_en)

    # 2. Chinese keys + missing optional fields
    def t_norm_zh():
        raw = {
            "文件名": "图1.pdf", "格式": "PDF", "物理尺寸": [89, 67], "单位": "mm",
            "分辨率": "600 dpi", "颜色模式": "RGB", "字体": "宋体",
            "字体嵌入": "是", "透明度": "否", "线宽": 0.8,
            "文件大小上限": "1.5 MB",
        }
        r = normalize_requirements(raw)
        assert r["file_name"] == "图1.pdf"
        assert r["format"] == "pdf"
        assert abs(r["size_inches"][0] - 89 / 25.4) < 1e-6, r["size_inches"]
        assert abs(r["size_inches"][1] - 67 / 25.4) < 1e-6
        assert r["dpi"] == 600
        assert r["color_mode"] == "RGB"
        assert r["font"] == ["SimSun"], r["font"]
        assert r["font_embedded"] is True
        assert r["transparency"] is False
        assert abs(r["line_width"] - 0.8) < 1e-9
        assert abs(r["max_file_size_mb"] - 1.5) < 1e-9
        # unspecified fields stay None / empty
        assert r["compression"] is None
        assert r["background"] is None
        assert r["output_contract"] is None
    check("normalize chinese keys and missing fields", t_norm_zh)

    # 3. nested containers + aliases
    def t_norm_nested():
        raw = {
            "case_id": "nested-1",
            "spec": {
                "filename": "fig.pdf", "file_format": "pdf",
                "figsize": {"width": 4.25, "height": 3.1, "unit": "inch"},
                "resolution_dpi": 300, "color_space": "灰度",
                "embed_fonts": True, "transparent": True,
                "linewidth_pt": 1.0, "max_file_size": "800 KB",
            },
            "output_contract": {"fields": ["artwork_path", "preflight_path",
                                           "all_pass", "notes"]},
        }
        r = normalize_requirements(raw)
        assert r["case_id"] == "nested-1"
        assert r["file_name"] == "fig.pdf"
        assert r["size_inches"] == [4.25, 3.1]
        assert r["dpi"] == 300
        assert r["color_mode"] == "GRAYSCALE"
        assert r["transparency"] is True
        assert abs(r["line_width"] - 1.0) < 1e-9
        assert abs(r["max_file_size_mb"] - 800 / 1024.0) < 1e-9
        assert r["output_contract"]["fields"][0] == "artwork_path"
    check("normalize nested spec aliases", t_norm_nested)

    # 4. physical size variants
    def t_size_variants():
        r = normalize_requirements({"file_name": "a.tif",
                                    "physical_size": "3.5 x 2.625 in"})
        assert abs(r["size_inches"][0] - 3.5) < 1e-6
        r = normalize_requirements({"file_name": "a.tif",
                                    "physical_size_cm": [10, 5]})
        assert abs(r["size_inches"][0] - 10 / 2.54) < 1e-6
        r = normalize_requirements({"file_name": "a.tif",
                                    "width_mm": 50, "height_mm": 25})
        assert abs(r["size_inches"][0] - 50 / 25.4) < 1e-6
        r = normalize_requirements({"file_name": "a.tif", "format": "tiff"})
        assert r["size_inches"] is None
    check("physical size variants", t_size_variants)

    # 5. TIFF measurement with Pillow, plus raw parser
    def t_tiff():
        try:
            from PIL import Image
        except ImportError:
            skipped.append("TIFF measurement (Pillow unavailable)")
            return
        tmp = Path(tempfile.mkdtemp(prefix="g3core_tiff_"))
        try:
            p = tmp / "rgb.tif"
            _selftest_make_tiff(p, "RGB", "tiff_lzw", 300, (60, 40))
            m = measure_file(p)
            assert m["format"] == "TIFF", m["format"]
            assert m["readable"] is True
            assert m["color_mode"] == "RGB", m["color_mode"]
            assert m["compression"] == "LZW", m["compression"]
            assert abs(m["dpi"] - 300) < 0.01, m["dpi"]
            assert abs(m["physical_size_inches"][0] - 0.2) < 1e-3, m["physical_size_inches"]
            assert m["transparency"] is False
            # raw parser on same bytes
            tags = parse_tiff_tags(read_bytes(p))
            raw = _tiff_tags_summary(tags)
            assert raw["width"] == 60 and raw["height"] == 40
            assert raw["compression"] == "LZW"
            assert raw["color_mode"] == "RGB"
            p2 = tmp / "cmyk.tif"
            _selftest_make_tiff(p2, "CMYK", "tiff_lzw", 300, (20, 10))
            m2 = measure_file(p2)
            assert m2["color_mode"] == "CMYK", m2["color_mode"]
            p3 = tmp / "gray.tif"
            _selftest_make_tiff(p3, "GRAYSCALE", "tiff_deflate", 600, (20, 10))
            m3 = measure_file(p3)
            assert m3["color_mode"] == "GRAYSCALE", m3["color_mode"]
            assert m3["compression"] == "DEFLATE", m3["compression"]
            p4 = tmp / "rgba.tif"
            _selftest_make_tiff(p4, "RGB", "tiff_lzw", 300, (20, 10), alpha=True)
            m4 = measure_file(p4)
            assert m4["color_mode"] == "RGB", m4["color_mode"]
            assert m4["transparency"] is True, m4["transparency"]
        finally:
            shutil.rmtree(str(tmp), ignore_errors=True)
    check("TIFF measurement (raw parser + Pillow)", t_tiff)

    # 6. PDF measurement
    def t_pdf():
        try:
            import matplotlib
        except ImportError:
            skipped.append("PDF/EPS measurement (matplotlib unavailable)")
            return
        old_backend = matplotlib.get_backend()
        try:
            matplotlib.use("Agg", force=True)
            import matplotlib.pyplot as plt
            tmp = Path(tempfile.mkdtemp(prefix="g3core_pdf_"))
            try:
                plt.rcParams["pdf.fonttype"] = 42
                plt.rcParams["ps.fonttype"] = 42
                fig, ax = plt.subplots(figsize=(3.0, 2.0))
                ax.plot([0, 1, 2], [0, 1, 0], color="C0")
                ax.set_xlabel("x")
                fig.savefig(str(tmp / "a.pdf"), format="pdf")
                fig.savefig(str(tmp / "a_tr.pdf"), format="pdf", transparent=True)
                fig.savefig(str(tmp / "a.eps"), format="eps")
                plt.close(fig)
                fig2, ax2 = plt.subplots(figsize=(2.0, 1.5))
                ax2.imshow([[0, 1, 2], [3, 4, 5]], aspect="auto")
                fig2.savefig(str(tmp / "img.pdf"), format="pdf", dpi=120)
                plt.close(fig2)
                m_img = measure_file(tmp / "img.pdf")
                eff = []
                for item in (m_img.get("info") or {}).get("image_dpi") or []:
                    eff.extend(item.get("effective_dpi") or [])
                assert eff and all(abs(float(v) - 120.0) < 1.0 for v in eff), \
                    (m_img.get("info") or {}).get("image_dpi")
                assert (m_img.get("info") or {}).get("images", 0) >= 1
                req_img = normalize_requirements({
                    "file_name": "img.pdf", "format": "PDF", "dpi": 120,
                    "physical_size": [2.0, 1.5], "color_mode": "RGB"})
                pf_img = build_preflight(req_img, m_img)
                dpi_chk = {c["metric"]: c for c in pf_img["checks"]}.get("dpi", {})
                assert dpi_chk.get("pass") is True, dpi_chk
                req_img_hi = normalize_requirements({
                    "file_name": "img.pdf", "format": "PDF", "dpi": 300})
                pf_img_hi = build_preflight(req_img_hi, m_img)
                dpi_hi = {c["metric"]: c for c in pf_img_hi["checks"]}.get("dpi", {})
                assert dpi_hi.get("pass") is False, dpi_hi
                m = measure_file(tmp / "a.pdf")
                assert m["format"] == "PDF"
                assert m["readable"] is True
                assert abs(m["physical_size_inches"][0] - 3.0) < 0.01, m["physical_size_inches"]
                assert abs(m["physical_size_inches"][1] - 2.0) < 0.01
                assert m["font_embedded"] is True, m["font_embedded"]
                assert m["color_mode"] == "RGB", m["color_mode"]
                assert m["transparency"] is False, m["transparency"]
                assert m["compression"] == "DEFLATE", m["compression"]
                mtr = measure_file(tmp / "a_tr.pdf")
                assert mtr["transparency"] is True, mtr["transparency"]
                # force raw-only path by calling the raw parser functions
                data = read_bytes(tmp / "a.pdf")
                objs = _pdf_objects(data)
                fonts_raw = _raw_pdf_fonts(objs)
                assert fonts_raw and all(f["embedded"] for f in fonts_raw), fonts_raw
                cands = _pdf_content_candidates(data, objs)
                assert cands and _pdf_color_mode(cands[0]) == "RGB"
                assert _pdf_bg_transparent(cands[0]) is False
                me = measure_file(tmp / "a.eps")
                assert me["format"] == "EPS"
                assert me["readable"] is True
                assert me["font_embedded"] is True, me["font_embedded"]
                assert abs(me["physical_size_inches"][0] - 3.0) < 0.01, me["physical_size_inches"]
                assert me["transparency"] is False
                assert me["color_mode"] == "RGB", me["color_mode"]
            finally:
                shutil.rmtree(str(tmp), ignore_errors=True)
        finally:
            try:
                matplotlib.use(old_backend, force=True)
            except Exception:
                pass
    check("PDF/EPS measurement (pypdf + raw fallback)", t_pdf)

    # 7. preflight building / aliases
    def t_preflight():
        req = normalize_requirements({
            "file_name": "x.tif", "format": "TIFF", "dpi": 300,
            "physical_size": [3.5, 2.625], "color_mode": "CMYK",
            "compression": "LZW", "font_embedded": True, "transparency": False,
            "max_file_size_mb": 2,
        })
        meas = {
            "file_name": "x.tif", "format": "TIFF", "size_bytes": 800000,
            "file_size_mb": 0.763, "physical_size_inches": [3.5, 2.6233],
            "dpi": 300.0, "color_mode": "CMYK", "compression": "LZW",
            "font_embedded": None, "transparency": False, "readable": True,
            "info": {"images": 0}, "notes": [], "methods": ["synthetic"],
        }
        pf = build_preflight(req, meas)
        assert pf["all_pass"] is True, pf["checks"]
        assert pf["checks"][0]["metric"] == "format"
        names = [c["metric"] for c in pf["checks"]]
        for n in ("format", "dpi", "physical_size", "color_mode", "compression",
                  "file_size_mb", "font_embedded", "transparency", "readable"):
            assert n in names, names
        # failing variant
        req2 = normalize_requirements({"file_name": "x.eps", "format": "EPS",
                                       "transparency": True})
        meas2 = {"file_name": "x.eps", "format": "EPS", "size_bytes": 10,
                 "physical_size_inches": [2, 1], "dpi": None, "color_mode": "RGB",
                 "compression": "NONE", "font_embedded": True,
                 "transparency": False, "readable": True, "info": {"images": 0},
                 "notes": [], "methods": []}
        pf2 = build_preflight(req2, meas2)
        assert pf2["all_pass"] is False
        tr = [c for c in pf2["checks"] if c["metric"] == "transparency"][0]
        assert tr["pass"] is False and tr["measured"] is False
    check("preflight build and pass/fail semantics", t_preflight)

    # 8. contract helpers
    def t_contract():
        contract = {"fields": ["file_path", "preflight", "status", "all_pass",
                               "file_size_mb", "uncertainty"]}
        names = contract_field_names(contract)
        assert names == ["file_path", "preflight", "status", "all_pass",
                         "file_size_mb", "uncertainty"], names
        base = {
            "case_id": "c1", "status": "complete", "all_pass": True,
            "file_path": "figure1.tif", "preflight_path": "preflight.json",
            "preflight": {"checks": [], "all_pass": True},
            "measured": {"file_size_mb": 0.5},
            "uncertainty": ["note"], "summary": "ok",
        }
        out = fill_output_contract(dict(base), contract)
        assert out["file_path"] == "figure1.tif"
        assert out["preflight"] == base["preflight"]
        assert out["file_size_mb"] == 0.5
        assert out["contract_fill"]["file_path"] == "file_path"
    check("output_contract field mapping", t_contract)

    # 9. environment probe
    def t_probe():
        env = probe_environment()
        assert "libraries" in env and "capabilities" in env
        assert "matplotlib" in env["libraries"]
        assert isinstance(env["tools"], dict)
    check("environment probe", t_probe)

    print("=" * 64)
    print("artwork_core self-test (version %s)" % VERSION)
    for p in passed:
        print("  PASS  %s" % p)
    for s in skipped:
        print("  SKIP  %s" % s)
    for f in failed:
        print("  FAIL  %s" % f)
    if failed:
        print("SELF-TEST FAILED: %d passed, %d skipped, %d failed"
              % (len(passed), len(skipped), len(failed)))
        return 1
    print("SELF-TEST OK artwork_core %s (%d passed, %d skipped)"
          % (VERSION, len(passed), len(skipped)))
    return 0


def _cli():
    ap = argparse.ArgumentParser(
        description="G3 artwork export / preflight shared core library "
                    "(no direct production CLI; use export_artwork.py or "
                    "preflight_artwork.py)")
    ap.add_argument("--self-test", action="store_true",
                    help="run the built-in self-test and exit")
    ap.add_argument("--version", action="store_true",
                    help="print version and exit")
    args = ap.parse_args()
    if args.version:
        print("%s %s" % (TOOL_NAME, VERSION))
        return 0
    if args.self_test:
        return self_test()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
