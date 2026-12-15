#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G3 export_artwork.py - export a matplotlib figure to TIFF/PDF/EPS according
to a technical requirements JSON, then measure the real output and write
preflight.json + result.json.

Invocation required by the challenge:
    export_artwork.py <requirements.json> <figure_script.py> <output_dir>

Only the Python standard library is required.  matplotlib is needed to load
the supplied figure script; Pillow is needed for TIFF output; pypdf is
optional (a raw PDF parser is used when it is missing).  Missing optional
dependencies are reported and, where possible, handled by an honest fallback.

Exit codes:
    0  target file exported (preflight checks may still fail; see preflight)
    1  hard failure (no usable target file produced)
    2  command line usage error
"""
from __future__ import annotations

# Prevent __pycache__ from being written into the submitted skill directory.
import sys
sys.dont_write_bytecode = True

import argparse
import copy
import importlib.util
import io
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time
import traceback
import warnings
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artwork_core as core  # noqa: E402

VERSION = core.VERSION


# ---------------------------------------------------------------------------
# diagnostics capture
# ---------------------------------------------------------------------------

class _ListHandler(logging.Handler):
    def __init__(self, sink):
        super().__init__(level=logging.WARNING)
        self.sink = sink

    def emit(self, record):
        try:
            self.sink.append(self.format(record))
        except Exception:
            pass


def _dedupe(items):
    out = []
    seen = set()
    for x in items:
        s = str(x).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _classify_diagnostics(warn_msgs, log_msgs):
    glyph = []
    font_missing = []
    other = []
    for m in list(warn_msgs) + list(log_msgs):
        low = m.lower()
        if "missing from font" in low or "glyph" in low and "missing" in low:
            glyph.append(m)
        elif "findfont" in low or "font family" in low and "not found" in low:
            font_missing.append(m)
        elif "font" in low and "not found" in low:
            font_missing.append(m)
        else:
            other.append(m)
    return _dedupe(glyph), _dedupe(font_missing), _dedupe(other)


# ---------------------------------------------------------------------------
# matplotlib setup / font resolution
# ---------------------------------------------------------------------------

def _matplotlib():
    import matplotlib
    try:
        matplotlib.use("Agg", force=True)
    except Exception:
        pass
    import matplotlib.pyplot as plt
    return matplotlib, plt


_CJK_CANDIDATES = [
    "Noto Sans CJK SC", "Source Han Sans SC", "Source Han Sans CN",
    "WenQuanYi Zen Hei", "Microsoft YaHei", "SimHei", "PingFang SC",
    "Hiragino Sans GB", "STHeiti", "Heiti TC", "Arial Unicode MS",
    "Noto Serif CJK SC", "SimSun", "Noto Sans SC",
]


def _font_available(font_manager, name):
    try:
        font_manager.findfont(name, fallback_to_default=False)
        return True
    except Exception:
        return False


_RC_BASELINE = None
_RC_KEYS = ["pdf.fonttype", "ps.fonttype", "savefig.bbox", "lines.linewidth",
            "font.family", "font.sans-serif", "font.serif", "pdf.compression"]


def _apply_style(req, uncertainty):
    """Set rcParams before the figure script is imported/executed."""
    global _RC_BASELINE
    matplotlib, plt = _matplotlib()
    # When several exports run in one Python process (e.g. the self-test),
    # restore the rcParams we touch so earlier requirements do not leak.
    if _RC_BASELINE is None:
        _RC_BASELINE = {k: copy.deepcopy(plt.rcParams[k]) for k in _RC_KEYS
                        if k in plt.rcParams}
    else:
        for k, v in _RC_BASELINE.items():
            try:
                plt.rcParams[k] = copy.deepcopy(v)
            except Exception:
                pass
    applied = {
        "matplotlib": getattr(matplotlib, "__version__", "unknown"),
        "backend": str(matplotlib.get_backend()),
        "line_width": req.get("line_width"),
    }
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    plt.rcParams["savefig.bbox"] = "standard"
    if req.get("line_width") is not None:
        plt.rcParams["lines.linewidth"] = float(req["line_width"])

    from matplotlib import font_manager

    # Probing font availability is expected to miss many names; silence
    # matplotlib's findfont logging while probing so it does not spam stderr.
    fm_logger = logging.getLogger("matplotlib.font_manager")
    previous_level = fm_logger.level
    fm_logger.setLevel(logging.ERROR)
    try:
        cjk = None
        for cand in _CJK_CANDIDATES:
            if _font_available(font_manager, cand):
                cjk = cand
                break
        applied["cjk_fallback"] = cjk

        requested = list(req.get("font") or [])
        resolved = []
        missing = []
        for name in requested:
            if _font_available(font_manager, name):
                resolved.append(name)
            else:
                missing.append(name)
    finally:
        fm_logger.setLevel(previous_level)
    if missing:
        uncertainty.append(
            "requested font(s) not available in this environment: %s; matplotlib "
            "fell back to the remaining/default font chain" % ", ".join(missing))
    if resolved:
        chain = list(resolved)
        if "DejaVu Sans" not in chain:
            chain.append("DejaVu Sans")
        if cjk and cjk not in chain:
            chain.append(cjk)
        plt.rcParams["font.family"] = chain
        plt.rcParams["font.sans-serif"] = list(dict.fromkeys(
            chain + list(plt.rcParams.get("font.sans-serif", []))))
    else:
        chain = list(plt.rcParams.get("font.family", ["sans-serif"]))
        if cjk:
            plt.rcParams["font.sans-serif"] = list(dict.fromkeys(
                list(plt.rcParams.get("font.sans-serif", [])) + [cjk]))
            plt.rcParams["font.serif"] = list(dict.fromkeys(
                list(plt.rcParams.get("font.serif", [])) + [cjk]))
            if cjk not in chain:
                chain = chain + [cjk]
            plt.rcParams["font.family"] = chain
    applied["fonts_requested"] = requested
    applied["fonts_resolved"] = resolved
    applied["fonts_missing"] = missing
    applied["font_family_chain"] = chain
    return applied


# ---------------------------------------------------------------------------
# figure loading
# ---------------------------------------------------------------------------

def _load_figure(script_path):
    script = Path(script_path).resolve()
    if not script.is_file():
        raise FileNotFoundError("figure script not found: %s" % script)
    parent = str(script.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    modname = "_g3_figure_%s_%s" % (
        re.sub(r"\W+", "_", script.stem),
        abs(hash(str(script))) % 1000000)
    spec = importlib.util.spec_from_file_location(modname, str(script))
    if spec is None or spec.loader is None:
        raise ImportError("cannot load figure script: %s" % script)
    module = importlib.util.module_from_spec(spec)
    sys.modules[modname] = module
    old_cwd = os.getcwd()
    try:
        os.chdir(parent)
        spec.loader.exec_module(module)
        maker = getattr(module, "make_figure", None)
        if not callable(maker):
            raise AttributeError(
                "figure script %s does not define a callable make_figure()" % script.name)
        fig = maker()
    finally:
        try:
            os.chdir(old_cwd)
        except Exception:
            pass
    if fig is None:
        # Tolerate a figure script that builds a figure via pyplot but forgets
        # to return it; this is still the figure it drew.
        try:
            import matplotlib.pyplot as plt
            if plt.get_fignums():
                fig = plt.gcf()
        except Exception:
            pass
    if isinstance(fig, (tuple, list)):
        for item in fig:
            if hasattr(item, "savefig") and hasattr(item, "set_size_inches"):
                fig = item
                break
    if fig is None or not hasattr(fig, "savefig") or not hasattr(fig, "set_size_inches"):
        raise TypeError("make_figure() must return a matplotlib Figure object")
    return fig


# ---------------------------------------------------------------------------
# colour conversion helpers
# ---------------------------------------------------------------------------

def _flatten_on_white(img):
    from PIL import Image
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        rgba = img.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(background, rgba).convert("RGB")
    if img.mode == "CMYK":
        return img.convert("RGB")
    if img.mode != "RGB":
        return img.convert("RGB")
    return img


def _rgb_to_cmyk(img):
    """Return (CMYK image, method description, limitation note or None)."""
    rgb = _flatten_on_white(img)
    profile = None
    try:
        profile = core.find_cmyk_icc()
    except Exception:
        profile = None
    if profile:
        try:
            from PIL import ImageCms
            srgb = ImageCms.createProfile("sRGB")
            cmyk_prof = ImageCms.getOpenProfile(profile["path"])
            out = ImageCms.profileToProfile(rgb, srgb, cmyk_prof,
                                            outputMode="CMYK")
            if out.mode == "CMYK":
                return out, ("Pillow ImageCms sRGB -> CMYK profile '%s'"
                             % profile.get("description", profile["path"])), None
        except Exception as exc:
            method = "Pillow direct convert('CMYK') after ImageCms failed: %s" % exc
            return rgb.convert("CMYK"), method, (
                "CMYK conversion used Pillow's direct convert('CMYK') because the "
                "ICC colour-management conversion failed")
    return rgb.convert("CMYK"), (
        "Pillow direct convert('CMYK') (no CMYK ICC profile available; "
        "colours are an approximation)"), (
        "no CMYK ICC profile was available; RGB->CMYK was a direct Pillow "
        "conversion, so print colours may differ from colour-managed CMYK")


# ---------------------------------------------------------------------------
# format exporters
# ---------------------------------------------------------------------------

_PILLOW_COMPRESSION = {
    "NONE": "raw",
    "LZW": "tiff_lzw",
    "DEFLATE": "tiff_deflate",
    "PACKBITS": "packbits",
    "JPEG": "jpeg",
}


def _tiff_compression_name(req):
    comp = req.get("compression") or "LZW"
    if comp in _PILLOW_COMPRESSION:
        return _PILLOW_COMPRESSION[comp], comp
    return "tiff_lzw", None


def _force_opaque(fig, req, applied):
    try:
        from matplotlib.colors import is_color_like
        color = req.get("background") or "white"
        if not is_color_like(color):
            color = "white"
        fig.patch.set_facecolor(color)
        fig.patch.set_alpha(1.0)
        applied["background"] = color
    except Exception:
        pass


def _export_tiff(fig, path, req, applied, uncertainty, limitations):
    from PIL import Image
    import matplotlib.pyplot as plt
    plt.rcParams["savefig.bbox"] = "standard"
    dpi = req.get("dpi") or float(fig.get_dpi() or 100.0)
    req_dpi = dpi
    transparency = bool(req.get("transparency"))
    pil_comp, comp_name = _tiff_compression_name(req)
    if comp_name is None:
        uncertainty.append(
            "requested TIFF compression '%s' is not supported by Pillow; "
            "LZW was used instead" % req.get("compression"))
    opaque = not transparency
    if opaque:
        _force_opaque(fig, req, applied)
    applied["transparency"] = transparency
    applied["dpi"] = req_dpi
    applied["compression"] = pil_comp
    # Render to a temporary TIFF and atomically replace the destination.  This
    # also avoids Windows/Pillow issues when overwriting an existing TIFF whose
    # pixel mode differs (e.g. RGBA -> RGB) from an earlier run.
    fd, tmp_render = tempfile.mkstemp(prefix=".g3render_", suffix=".tif",
                                      dir=str(path.parent))
    os.close(fd)
    fd, tmp_out = tempfile.mkstemp(prefix=".g3out_", suffix=".tif",
                                   dir=str(path.parent))
    os.close(fd)
    try:
        fig.savefig(tmp_render, format="tiff", dpi=req_dpi,
                    transparent=transparency,
                    pil_kwargs={"compression": pil_comp})
        # Post-process colour mode / alpha channel with Pillow while keeping
        # the pixel grid and dpi resolution untouched.
        with Image.open(tmp_render) as im:
            im.load()
            img = im.copy()
        target = req.get("color_mode") or "RGB"
        if transparency:
            if target == "GRAYSCALE":
                rgba = img.convert("RGBA")
                alpha = rgba.getchannel("A")
                lum = rgba.convert("L")
                out = Image.merge("LA", (lum, alpha))
                applied["color_conversion"] = "RGBA -> LA (grayscale + alpha)"
            elif target == "CMYK":
                out = img.convert("RGBA") if img.mode != "RGBA" else img
                applied["color_conversion"] = (
                    "CMYK + alpha is not representable with the Pillow TIFF path; "
                    "RGBA kept to preserve transparency")
                uncertainty.append(
                    "both CMYK and transparency were requested for TIFF; Pillow "
                    "cannot store CMYK together with an alpha channel, so the file "
                    "was saved as RGBA (transparency preserved, colour_mode is RGB). "
                    "The preflight report reflects this mismatch honestly")
            else:
                out = img.convert("RGBA") if img.mode != "RGBA" else img
                applied["color_conversion"] = "RGBA (transparent background)"
        else:
            if target == "CMYK":
                out, method, lim = _rgb_to_cmyk(img)
                applied["color_conversion"] = method
                if lim:
                    limitations.append(lim)
            elif target == "GRAYSCALE":
                out = _flatten_on_white(img).convert("L")
                applied["color_conversion"] = "RGB -> L (grayscale)"
            else:
                out = _flatten_on_white(img)
                applied["color_conversion"] = "RGB (opaque)"
        out.save(tmp_out, format="TIFF", dpi=(req_dpi, req_dpi),
                 compression=pil_comp)
        os.replace(tmp_out, str(path))
    finally:
        for leftover in (tmp_render, tmp_out):
            try:
                if os.path.exists(leftover):
                    os.remove(leftover)
            except Exception:
                pass
    applied["color_mode_requested"] = target
    applied["color_mode_written"] = {"RGB": "RGB", "GRAYSCALE": "L",
                                     "CMYK": "CMYK"}.get(target, target)
    return


def _export_pdf(fig, path, req, applied, uncertainty, limitations):
    import matplotlib.pyplot as plt
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    plt.rcParams["savefig.bbox"] = "standard"
    dpi = req.get("dpi") or None
    transparency = bool(req.get("transparency"))
    comp = req.get("compression")
    if comp == "NONE":
        plt.rcParams["pdf.compression"] = 0
        applied["pdf_compression"] = 0
    else:
        plt.rcParams["pdf.compression"] = 6
        applied["pdf_compression"] = 6
        if comp in ("LZW", "PACKBITS", "JPEG", "CCITT"):
            uncertainty.append(
                "requested compression '%s' is not supported by matplotlib's PDF "
                "backend; PDF streams are stored with Flate (DEFLATE)" % comp)
    if transparency:
        applied["transparency"] = True
    else:
        _force_opaque(fig, req, applied)
        applied["transparency"] = False
    applied["dpi"] = dpi
    fig.savefig(str(path), format="pdf", dpi=dpi, transparent=transparency)
    applied.setdefault("color_conversion", "none (PDF colour operators emitted by matplotlib)")
    if req.get("color_mode") in ("GRAYSCALE", "CMYK"):
        limitations.append(
            "PDF colour conversion to %s is not performed by matplotlib and no "
            "Ghostscript/Adobe converter was run; the preflight report records "
            "the colour mode actually present in the file" % req.get("color_mode"))
    return


def _clamp01(v):
    return max(0.0, min(1.0, float(v)))


def _rgb_to_gray(r, g, b):
    return 0.299 * _clamp01(r) + 0.587 * _clamp01(g) + 0.114 * _clamp01(b)


def _cmyk_to_rgb(c, m, y, k):
    c, m, y, k = _clamp01(c), _clamp01(m), _clamp01(y), _clamp01(k)
    return (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)


def _rgb_to_cmyk_tuple(r, g, b):
    r, g, b = _clamp01(r), _clamp01(g), _clamp01(b)
    k = 1.0 - max(r, g, b)
    if k >= 1.0 - 1e-9:
        return 0.0, 0.0, 0.0, 1.0
    c = (1.0 - r - k) / (1.0 - k)
    m = (1.0 - g - k) / (1.0 - k)
    y = (1.0 - b - k) / (1.0 - k)
    return c, m, y, k


def _convert_eps_colors(text, target):
    """Rewrite PostScript colour operators for vector-only EPS figures."""
    num = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
    rgb_re = re.compile(r"(?m)^(\s*)(" + num + r")\s+(" + num + r")\s+(" + num +
                        r")\s+setrgbcolor\b")
    cmyk_re = re.compile(r"(?m)^(\s*)(" + num + r")\s+(" + num + r")\s+(" + num +
                         r")\s+(" + num + r")\s+setcmykcolor\b")
    gray_re = re.compile(r"(?m)^(\s*)(" + num + r")\s+setgray\b")
    if target == "GRAYSCALE":
        def rep_rgb(m):
            lum = _rgb_to_gray(float(m.group(2)), float(m.group(3)), float(m.group(4)))
            return "%s%.4f setgray" % (m.group(1), lum)

        def rep_cmyk(m):
            r, g, b = _cmyk_to_rgb(*(float(m.group(i)) for i in range(2, 6)))
            return "%s%.4f setgray" % (m.group(1), _rgb_to_gray(r, g, b))

        new = rgb_re.sub(rep_rgb, text)
        new = cmyk_re.sub(rep_cmyk, new)
        return new
    if target == "CMYK":
        def rep_rgb2(m):
            c, mm, y, k = _rgb_to_cmyk_tuple(float(m.group(2)), float(m.group(3)),
                                             float(m.group(4)))
            return "%s%.4f %.4f %.4f %.4f setcmykcolor" % (
                m.group(1), c, mm, y, k)

        def rep_gray(m):
            g = _clamp01(float(m.group(2)))
            return "%s0 0 0 %.4f setcmykcolor" % (m.group(1), 1.0 - g)

        new = rgb_re.sub(rep_rgb2, text)
        new = gray_re.sub(rep_gray, new)
        return new
    return text


def _export_eps(fig, path, req, applied, uncertainty, limitations):
    import matplotlib.pyplot as plt
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    plt.rcParams["savefig.bbox"] = "standard"
    dpi = req.get("dpi") or None
    transparency = bool(req.get("transparency"))
    if transparency:
        uncertainty.append(
            "EPS/PostScript has no alpha channel; the figure was exported opaque. "
            "The transparency preflight check reports measured=false")
    _force_opaque(fig, req, applied)
    applied["transparency"] = False
    applied["dpi"] = dpi
    fig.savefig(str(path), format="eps", dpi=dpi, transparent=False)

    target = req.get("color_mode")
    applied["color_conversion"] = "none"
    if target in ("GRAYSCALE", "CMYK"):
        raw = core.read_bytes(path)
        text = raw.decode("latin-1", errors="replace")
        has_images = core.eps_image_op_count(text) > 0
        if has_images:
            uncertainty.append(
                "EPS contains raster image operators; automatic %s conversion of "
                "vector colour operators was skipped" % target)
            limitations.append(
                "EPS colour conversion was skipped because raster image operators "
                "are present")
        else:
            method = {
                "GRAYSCALE": "EPS vector colour operators rewritten with the "
                             "BT.601 luma formula (setrgbcolor/setcmykcolor -> setgray)",
                "CMYK": "EPS vector colour operators rewritten with a direct "
                        "RGB->CMYK formula (setrgbcolor/setgray -> setcmykcolor)",
            }[target]
            new_text = _convert_eps_colors(text, target)
            if new_text != text:
                Path(str(path)).write_bytes(new_text.encode("latin-1",
                                                           errors="replace"))
                applied["color_conversion"] = method
            else:
                applied["color_conversion"] = "no colour operator needed rewriting"
    return


# ---------------------------------------------------------------------------
# case / output contract discovery
# ---------------------------------------------------------------------------

_CONTRACT_KEYS = ("output_contract", "outputcontract", "output_schema",
                  "required_outputs", "required_fields", "contract",
                  "输出契约", "输出合同", "required_output")


def _walk_find_contract(obj, depth=0):
    if depth > 4:
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower().replace(" ", "_") in _CONTRACT_KEYS and isinstance(v, (dict, list)):
                return v
        for v in obj.values():
            got = _walk_find_contract(v, depth + 1)
            if got is not None:
                return got
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict):
                got = _walk_find_contract(item, depth + 1)
                if got is not None:
                    return got
    return None


def _extract_contract_from_md(text):
    for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.S):
        block = m.group(1).strip()
        if "output_contract" not in block and "outputContract" not in block:
            continue
        try:
            obj = json.loads(block)
        except Exception:
            continue
        got = _walk_find_contract(obj)
        if got is not None:
            return got
        if isinstance(obj, dict):
            for k in _CONTRACT_KEYS:
                if isinstance(obj.get(k), (dict, list)):
                    return obj[k]
    return None


def _discover_case_context(config_path, req, explicit_case_file=None, notes=None):
    notes = notes if notes is not None else []
    ctx = {
        "case_id": req.get("case_id"),
        "output_contract": req.get("output_contract"),
        "contract_source": ("requirements:output_contract"
                            if req.get("output_contract") is not None else None),
        "case_file": None,
    }
    cfg = Path(str(config_path)).resolve()
    candidates = []
    if explicit_case_file:
        candidates.append(Path(str(explicit_case_file)))
    else:
        candidates.extend([
            cfg.parent / "case.json",
            cfg.parent / "case.jsonc",
            cfg.parent.parent / "case.json",
            Path("/input/case.json"),
            Path.cwd() / "case.json",
        ])
    seen = set()
    for cand in candidates:
        try:
            rp = cand.resolve()
        except Exception:
            continue
        if str(rp) in seen:
            continue
        seen.add(str(rp))
        if not rp.is_file() or rp == cfg:
            continue
        try:
            obj = core.read_json_file(rp)
        except Exception as exc:
            notes.append("could not read case file %s: %s" % (rp, exc))
            continue
        if not isinstance(obj, dict):
            continue
        inner = obj.get("case") if isinstance(obj.get("case"), dict) else None
        source = obj
        if ctx["case_id"] is None:
            for src in ([obj, inner] if inner else [obj]):
                for k in ("case_id", "caseId", "caseID", "id"):
                    val = src.get(k) if isinstance(src, dict) else None
                    if isinstance(val, (str, int)) and str(val).strip():
                        ctx["case_id"] = str(val)
                        ctx["case_file"] = str(rp)
                        break
                if ctx["case_id"] is not None:
                    break
        if ctx["output_contract"] is None:
            contract = None
            for k in _CONTRACT_KEYS:
                if isinstance(obj.get(k), (dict, list)):
                    contract = obj[k]
                    break
            if contract is None and inner is not None:
                for k in _CONTRACT_KEYS:
                    if isinstance(inner.get(k), (dict, list)):
                        contract = inner[k]
                        break
            if contract is None:
                contract = _walk_find_contract(obj)
            if contract is not None:
                ctx["output_contract"] = contract
                ctx["contract_source"] = "case.json:output_contract"
                ctx["case_file"] = str(rp)
        if ctx["case_id"] is not None and ctx["output_contract"] is not None:
            break
    # light task.md fallback for the contract
    if ctx["output_contract"] is None:
        md_candidates = [cfg.parent / "task.md",
                         cfg.parent.parent / "task.md",
                         Path("/input/task.md"),
                         Path.cwd() / "task.md"]
        for md in md_candidates:
            if not md.is_file():
                continue
            try:
                text = md.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            contract = _extract_contract_from_md(text)
            if contract is not None:
                ctx["output_contract"] = contract
                ctx["contract_source"] = "%s:section/JSON parse" % md.name
                break
    return ctx


# ---------------------------------------------------------------------------
# result assembly
# ---------------------------------------------------------------------------

def _measured_summary(meas):
    return {
        "format": meas.get("format"),
        "size_bytes": meas.get("size_bytes"),
        "file_size_mb": meas.get("file_size_mb"),
        "physical_size_inches": meas.get("physical_size_inches"),
        "dpi": meas.get("dpi"),
        "color_mode": meas.get("color_mode"),
        "compression": meas.get("compression"),
        "font_embedded": meas.get("font_embedded"),
        "transparency": meas.get("transparency"),
        "readable": meas.get("readable"),
    }


def _build_base_result(req, case_ctx, preflight, meas, exported_rel,
                       requested_rel, status, applied, uncertainty, notes,
                       limitations, env, method, fallback_used):
    passed = sum(1 for c in (preflight.get("checks") or []) if c.get("pass") is True)
    total = len(preflight.get("checks") or [])
    summary = (
        "%s export %s: %d/%d preflight checks passed (all_pass=%s); status=%s."
        % (str(req.get("format") or "").upper(), exported_rel or "(none)",
           passed, total, str(bool(preflight.get("all_pass"))).lower(), status))
    result = {
        "case_id": case_ctx.get("case_id"),
        "status": status,
        "summary": summary,
        "tool": {"name": "export_artwork", "version": VERSION},
        "created_at": core.now_iso(),
        "file_name": req.get("file_name"),
        "requested_file_path": requested_rel,
        "file_path": exported_rel,
        "artwork_path": exported_rel,
        "preflight_path": "preflight.json",
        "result_path": "result.json",
        "format": meas.get("format") or (str(req.get("format") or "").upper() or None),
        "all_pass": bool(preflight.get("all_pass")),
        "checks": preflight.get("checks") or [],
        "preflight": preflight,
        "measured": _measured_summary(meas),
        # Convenience copies of the measured values; preflight.json remains
        # the authoritative check-by-check report.
        "file_size_mb": meas.get("file_size_mb"),
        "physical_size_inches": meas.get("physical_size_inches"),
        "dpi": meas.get("dpi"),
        "color_mode": meas.get("color_mode"),
        "compression": meas.get("compression"),
        "font_embedded": meas.get("font_embedded"),
        "transparency": meas.get("transparency"),
        "readable": meas.get("readable"),
        "file_size_limit_mb": req.get("max_file_size_mb"),
        "required": core.normalized_requirements_public(req),
        "applied": applied,
        "environment": {
            "python": env.get("python"),
            "platform": env.get("platform"),
            "libraries": {k: {"available": v.get("available"),
                              "version": v.get("version")}
                          for k, v in (env.get("libraries") or {}).items()},
            "tools": {k: bool(v) for k, v in (env.get("tools") or {}).items()},
            "capabilities": env.get("capabilities") or {},
        },
        "uncertainty": _dedupe(uncertainty),
        "notes": _dedupe(notes),
        "limitations": _dedupe(limitations),
        "fallback_used": bool(fallback_used),
        "method": method,
        "contract_source": case_ctx.get("contract_source"),
        "contract_received": case_ctx.get("output_contract"),
    }
    return result


_METHOD_TEXT = (
    "1) read the technical requirements JSON (accepts common English/Chinese key "
    "aliases and inch/mm/cm/pt units); 2) probe environment capabilities; "
    "3) apply line_width/font/pdf.fonttype/ps.fonttype rcParams before drawing, "
    "load the supplied figure script and call make_figure(); 4) set the exact "
    "physical size with fig.set_size_inches (no bbox_inches='tight'); "
    "5) save the target format with the requested dpi/compression/colour mode/"
    "transparency; 6) independently re-read the written bytes to measure format, "
    "physical size, dpi, colour mode, compression, embedded fonts, transparency "
    "and file size; 7) write preflight.json (required/measured/pass/all_pass) and "
    "result.json (case_id + output_contract fields + honest status/uncertainty)."
)


# ---------------------------------------------------------------------------
# main pipeline
# ---------------------------------------------------------------------------

def _write_failed(out_dir, case_id, message, req=None, contract=None):
    out = Path(out_dir)
    try:
        out.mkdir(parents=True, exist_ok=True)
        preflight = {
            "file": (req or {}).get("file_name"),
            "checks": [],
            "all_pass": False,
            "notes": [message],
            "info": {},
            "tool": {"name": core.TOOL_NAME, "version": VERSION},
            "generated_at": core.now_iso(),
        }
        core.write_json(out / "preflight.json", preflight)
        result = {
            "case_id": case_id,
            "status": "failed",
            "summary": "Export failed: %s" % message,
            "file_path": None,
            "preflight_path": "preflight.json",
            "result_path": "result.json",
            "all_pass": False,
            "checks": [],
            "preflight": preflight,
            "uncertainty": [message],
            "notes": [message],
            "limitations": [],
            "fallback_used": False,
            "tool": {"name": "export_artwork", "version": VERSION},
            "created_at": core.now_iso(),
            "method": _METHOD_TEXT,
        }
        if req:
            result["required"] = core.normalized_requirements_public(req)
            result["file_name"] = req.get("file_name")
            result["format"] = str(req.get("format") or "").upper() or None
        if contract is None:
            contract = (req or {}).get("output_contract")
        if contract is not None:
            core.fill_output_contract(result, contract)
        core.write_json(out / "result.json", result)
    except Exception as exc:
        print("[export_artwork] could not write failure report: %s" % exc,
              file=sys.stderr)
    return 1


def run_export(config_path, figure_script, output_dir, case_id=None,
               case_file=None, verbose=True):
    started = time.time()
    out_dir = Path(str(output_dir)).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    preflight_path = out_dir / "preflight.json"
    result_path = out_dir / "result.json"
    uncertainty = []
    notes = []
    limitations = []
    static_limitations = [
        "line width is applied through matplotlib rcParams before drawing and is "
        "not independently re-measured from the rendered output",
        "EPS/PostScript cannot carry an alpha channel; transparency is reported "
        "as measured=false for EPS",
        "PDF/EPS colour mode is inferred from content operators; colour "
        "management/conversion was not run through Ghostscript or Adobe software",
        "this Skill starts from a supplied make_figure() script and does not "
        "design, re-plot or scientifically edit the figure content",
    ]
    limitations.extend(static_limitations)

    def log(msg):
        if verbose:
            print("[export_artwork] " + msg)

    # ---- 1. requirements
    req = None
    try:
        raw = core.read_json_file(config_path)
        req = core.normalize_requirements(raw, source=config_path)
    except Exception as exc:
        msg = "cannot read/normalise requirements JSON: %s" % exc
        print("[export_artwork] ERROR " + msg, file=sys.stderr)
        return _write_failed(out_dir, case_id, msg, req)
    uncertainty.extend(req.get("warnings") or [])

    # ---- 2. case context
    try:
        case_ctx = _discover_case_context(config_path, req, case_file, notes)
    except Exception as exc:
        notes.append("case context discovery failed: %s" % exc)
        case_ctx = {"case_id": req.get("case_id"),
                    "output_contract": req.get("output_contract"),
                    "contract_source": None}
    if case_id:
        case_ctx["case_id"] = str(case_id)
    log("requirements: file_name=%s format=%s dpi=%s size_inches=%s color_mode=%s "
        "compression=%s transparency=%s font=%s font_embedded=%s line_width=%s "
        "max_file_size_mb=%s"
        % (req.get("file_name"), req.get("format"), req.get("dpi"),
           req.get("size_inches"), req.get("color_mode"), req.get("compression"),
           req.get("transparency"), req.get("font"), req.get("font_embedded"),
           req.get("line_width"), req.get("max_file_size_mb")))
    log("case_id=%s contract_source=%s"
        % (case_ctx.get("case_id"), case_ctx.get("contract_source")))

    env = core.probe_environment()
    log("environment: python=%s matplotlib=%s PIL=%s pypdf=%s"
        % (env.get("python"),
           (env["libraries"].get("matplotlib") or {}).get("version"),
           (env["libraries"].get("PIL") or {}).get("version"),
           (env["libraries"].get("pypdf") or {}).get("version")))

    # ---- 3. environment / matplotlib
    if not (env.get("libraries", {}).get("matplotlib", {}) or {}).get("available"):
        msg = ("matplotlib is not available in this environment: figure scripts "
               "providing make_figure() cannot be executed, so no artwork was "
               "exported")
        print("[export_artwork] ERROR " + msg, file=sys.stderr)
        return _write_failed(out_dir, case_ctx.get("case_id"), msg, req,
                             case_ctx.get("output_contract"))

    applied = {}
    try:
        applied = _apply_style(req, uncertainty)
    except Exception as exc:
        msg = "could not configure matplotlib: %s" % exc
        print("[export_artwork] ERROR " + msg, file=sys.stderr)
        return _write_failed(out_dir, case_ctx.get("case_id"), msg, req,
                             case_ctx.get("output_contract"))

    # ---- 4. load figure + export
    fig = None
    target_rel = req["file_name"]
    target_path = out_dir / target_rel
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = req["format"]
    fallback_used = False
    exported_rel = target_rel
    exported_path = target_path
    warn_msgs = []
    log_msgs = []

    handler = _ListHandler(log_msgs)
    mpl_logger = logging.getLogger("matplotlib")
    mpl_logger.addHandler(handler)
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                fig = _load_figure(figure_script)
                if applied.get("font_family_chain"):
                    try:
                        import matplotlib.pyplot as _plt
                        _plt.rcParams["font.family"] = list(applied["font_family_chain"])
                    except Exception:
                        pass
                if req.get("size_inches"):
                    target_size = (float(req["size_inches"][0]),
                                   float(req["size_inches"][1]))
                    try:
                        old_size = tuple(float(x) for x in fig.get_size_inches())
                    except Exception:
                        old_size = None
                    fig.set_size_inches(*target_size)
                    # When resizing a figure that has no layout engine, reflow
                    # margins so labels are not pushed outside/clipped at the
                    # new physical size.  The figure bbox (physical size) is
                    # unchanged; no bbox_inches='tight' is used.
                    if old_size and (abs(old_size[0] - target_size[0]) > 1e-6 or
                                     abs(old_size[1] - target_size[1]) > 1e-6):
                        try:
                            engine = fig.get_layout_engine()
                        except Exception:
                            engine = None
                        if engine is None:
                            try:
                                with warnings.catch_warnings():
                                    warnings.simplefilter("ignore")
                                    fig.tight_layout()
                                applied["layout"] = (
                                    "tight_layout() reflowed margins after resizing "
                                    "a figure that had no layout engine")
                            except Exception as exc:
                                applied["layout"] = (
                                    "size changed; tight_layout skipped: %s" % exc)
                        else:
                            applied["layout"] = "existing layout engine retained"
                try:
                    fig.canvas.draw()
                except Exception:
                    pass
                if fmt == "tiff":
                    pil_ok = bool((env.get("libraries", {}).get("PIL", {}) or {}).get("available"))
                    if not pil_ok:
                        # Honest fallback: produce a PDF and label it as such.
                        fb_rel = str(Path(target_rel).with_suffix(".pdf"))
                        fb_path = out_dir / fb_rel
                        _export_pdf(fig, fb_path, req, applied, uncertainty, limitations)
                        fallback_used = True
                        exported_rel = fb_rel
                        exported_path = fb_path
                        target_rel = target_rel
                        uncertainty.append(
                            "Pillow is not available, so the requested TIFF could "
                            "not be produced; a PDF fallback was written to %s and "
                            "the preflight report shows the format mismatch"
                            % fb_rel)
                    else:
                        _export_tiff(fig, target_path, req, applied, uncertainty,
                                     limitations)
                elif fmt == "pdf":
                    _export_pdf(fig, target_path, req, applied, uncertainty, limitations)
                elif fmt == "eps":
                    _export_eps(fig, target_path, req, applied, uncertainty, limitations)
                else:
                    raise ValueError(
                        "unsupported target format '%s' (supported: TIFF, PDF, EPS)" % fmt)
            except Exception as exc:
                msg = "export failed: %s: %s" % (type(exc).__name__, exc)
                tb = traceback.format_exc(limit=4)
                uncertainty.append(msg)
                notes.append(tb.strip().splitlines()[-1][:300])
                print("[export_artwork] ERROR " + msg, file=sys.stderr)
                if verbose:
                    print(tb, file=sys.stderr)
                fig = None
            finally:
                warn_msgs = [str(w.message) for w in caught]
    finally:
        mpl_logger.removeHandler(handler)
        if fig is not None:
            try:
                import matplotlib.pyplot as plt
                plt.close(fig)
            except Exception:
                pass

    glyph_warnings, font_warnings, other_warnings = _classify_diagnostics(
        warn_msgs, log_msgs)
    if font_warnings:
        uncertainty.extend("matplotlib font diagnostic: %s" % m
                           for m in font_warnings[:5])
    if other_warnings:
        notes.extend("matplotlib diagnostic: %s" % m for m in other_warnings[:8])

    # ---- 5. measure the file that actually exists
    if not exported_path.is_file():
        pf = {
            "file": None, "checks": [], "all_pass": False,
            "notes": uncertainty + ["target file was not produced"],
            "info": {}, "applied": applied,
            "tool": {"name": core.TOOL_NAME, "version": VERSION},
            "generated_at": core.now_iso(),
        }
        core.write_json(preflight_path, pf)
        result = _build_base_result(
            req, case_ctx, pf, {"format": None}, None, target_rel, "failed",
            applied, uncertainty, notes, limitations, env, _METHOD_TEXT,
            fallback_used)
        result["elapsed_sec"] = round(time.time() - started, 2)
        contract = case_ctx.get("output_contract")
        if contract is not None:
            core.fill_output_contract(result, contract)
        core.write_json(result_path, result)
        log("FAILED: target file was not produced; see result.json")
        return 1

    meas = core.measure_file(exported_path, expected_format=req.get("format"))
    preflight = core.build_preflight(req, meas, applied=applied,
                                     extra_notes=uncertainty)
    # glyph warnings are a real visual-completeness problem -> explicit failed check
    if glyph_warnings:
        preflight["checks"].append({
            "metric": "glyphs",
            "required": "no missing-glyph warnings",
            "measured": glyph_warnings[:5],
            "pass": False,
            "note": "matplotlib reported missing glyphs while rendering; text may "
                    "contain missing boxes. Add a font that covers these characters.",
        })
        preflight["all_pass"] = all(c.get("pass") is True
                                    for c in preflight["checks"])
        preflight["notes"].append(
            "missing-glyph warnings were raised during rendering: %s"
            % "; ".join(glyph_warnings[:3]))
    if fallback_used:
        preflight["all_pass"] = False
    # The format check was built against req.format; for a fallback export the
    # measured format differs, so all_pass is already false; make sure.
    if meas.get("format") != req.get("format", "").upper():
        preflight["all_pass"] = False

    passed = sum(1 for c in preflight["checks"] if c.get("pass") is True)
    total = len(preflight["checks"])
    unmeasured = sum(1 for c in preflight["checks"] if c.get("pass") is None)
    if preflight["all_pass"] and not fallback_used:
        status = "complete"
    else:
        status = "partial"
    if unmeasured:
        uncertainty.append(
            "%d preflight check(s) could not be measured from the output and are "
            "reported with measured=null, pass=null" % unmeasured)

    result_notes = _dedupe(list(notes) + list(preflight.get("notes") or []))
    result = _build_base_result(
        req, case_ctx, preflight, meas, exported_rel,
        req.get("file_name"), status, applied, uncertainty, result_notes,
        limitations, env, _METHOD_TEXT, fallback_used)
    result["elapsed_sec"] = round(time.time() - started, 2)
    core.write_json(preflight_path, preflight)
    contract = case_ctx.get("output_contract")
    if contract is not None:
        core.fill_output_contract(result, contract)
    core.write_json(result_path, result)

    log("exported: %s (%.1f KB)"
        % (exported_path, exported_path.stat().st_size / 1024.0))
    log("preflight: %d checks, %d passed, all_pass=%s"
        % (total, passed, str(bool(preflight["all_pass"])).lower()))
    for c in preflight["checks"]:
        if c.get("pass") is not True:
            log("  check %-14s required=%r measured=%r pass=%r"
                % (c.get("metric"), c.get("required"), c.get("measured"),
                   c.get("pass")))
    log("result: status=%s preflight=%s result=%s"
        % (status, preflight_path.name, result_path.name))
    return 0


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

_FIGURE_STUB = '''\
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

def make_figure():
    fig, ax = plt.subplots(figsize=(2.0, 1.5))
    x = [0, 1, 2, 3, 4]
    y = [0.0, 0.9, 0.4, 1.2, 0.7]
    ax.plot(x, y, marker="o", label="demo")
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    ax.set_title("export self-test")
    ax.legend(frameon=False)
    return fig
'''


def self_test():
    try:
        import matplotlib  # noqa: F401
        from PIL import Image  # noqa: F401
    except Exception as exc:
        print("SELF-TEST SKIPPED (matplotlib/Pillow unavailable: %s)" % exc)
        return 0

    tmp = Path(tempfile.mkdtemp(prefix="g3_export_selftest_"))
    passed = []
    failed = []

    def check(name, cond, detail=""):
        if cond:
            passed.append(name)
        else:
            failed.append("%s%s" % (name, (": " + detail) if detail else ""))

    try:
        script = tmp / "figure_stub.py"
        script.write_text(_FIGURE_STUB, encoding="utf-8")
        cases = [
            ("tiff_cmyk_lzw", "out_tiff", {
                "case_id": "selftest-tiff",
                "file_name": "figure.tif", "format": "TIFF", "dpi": 150,
                "physical_size": [2.0, 1.5], "color_mode": "CMYK",
                "compression": "LZW", "font": "Arial", "font_embedded": True,
                "transparency": False, "line_width": 1.2,
                "max_file_size_mb": 2,
                "output_contract": {"fields": [
                    "file_path", "preflight_path", "status", "all_pass",
                    "file_size_mb", "uncertainty"]},
            }, True, "complete"),
            ("pdf_vector_font_embedded", "out_pdf", {
                "case_id": "selftest-pdf",
                "file_name": "figure.pdf", "format": "PDF", "dpi": 300,
                "physical_size": [2.5, 2.0], "color_mode": "RGB",
                "font": "Arial", "font_embedded": True, "transparency": True,
                "line_width": 1.0, "max_file_size_mb": 2,
            }, True, "complete"),
            ("eps_basic", "out_eps", {
                "case_id": "selftest-eps",
                "file_name": "figure.eps", "format": "EPS", "dpi": 300,
                "physical_size": [3.0, 2.0], "color_mode": "RGB",
                "font": "Arial", "font_embedded": True, "transparency": False,
                "line_width": 0.8, "max_file_size_mb": 2,
            }, True, "complete"),
            ("eps_grayscale_conversion", "out_eps_gray", {
                "case_id": "selftest-eps-gray",
                "file_name": "figure_gray.eps", "format": "EPS",
                "physical_size": [2.0, 1.5], "color_mode": "GRAYSCALE",
                "font_embedded": True, "transparency": False,
            }, True, "complete"),
            ("eps_transparency_fails_honestly", "out_eps_trans", {
                "case_id": "selftest-eps-trans",
                "file_name": "figure_t.eps", "format": "EPS",
                "physical_size": [2.0, 1.5], "transparency": True,
            }, False, "partial"),
            ("pdf_unknown_font_reported", "out_pdf_font", {
                "case_id": "selftest-font",
                "file_name": "figure_f.pdf", "format": "PDF",
                "physical_size": [2.5, 2.0], "color_mode": "RGB",
                "font": "NoSuchFontForSelfTest", "font_embedded": True,
            }, True, "complete"),
        ]
        for name, subdir, cfg, expect_all_pass, expect_status in cases:
            out = tmp / subdir
            cfg_path = tmp / (subdir + ".json")
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                encoding="utf-8")
            code = run_export(cfg_path, script, out, verbose=False)
            preflight = json.loads((out / "preflight.json").read_text(encoding="utf-8"))
            result = json.loads((out / "result.json").read_text(encoding="utf-8"))
            check(name + ": exit 0", code == 0, "exit=%s" % code)
            check(name + ": result status", result.get("status") == expect_status,
                  "status=%s" % result.get("status"))
            check(name + ": all_pass", bool(result.get("all_pass")) == expect_all_pass,
                  "all_pass=%s checks=%s" % (
                      result.get("all_pass"),
                      [(c.get("metric"), c.get("measured"), c.get("pass"))
                       for c in preflight.get("checks", [])]))
            check(name + ": exported file exists",
                  (out / cfg["file_name"]).is_file())
            if name == "tiff_cmyk_lzw":
                chk = {c["metric"]: c for c in preflight["checks"]}
                check(name + ": CMYK measured",
                      chk.get("color_mode", {}).get("measured") == "CMYK",
                      str(chk.get("color_mode")))
                check(name + ": LZW measured",
                      chk.get("compression", {}).get("measured") == "LZW",
                      str(chk.get("compression")))
                check(name + ": dpi 150",
                      chk.get("dpi", {}).get("measured") == 150,
                      str(chk.get("dpi")))
                for field in ("file_path", "preflight_path", "status", "all_pass",
                              "file_size_mb", "uncertainty"):
                    check(name + ": contract field " + field,
                          field in result, "missing")
            if name == "pdf_vector_font_embedded":
                chk = {c["metric"]: c for c in preflight["checks"]}
                check(name + ": font embedded true",
                      chk.get("font_embedded", {}).get("measured") is True,
                      str(chk.get("font_embedded")))
                check(name + ": transparency true",
                      chk.get("transparency", {}).get("measured") is True,
                      str(chk.get("transparency")))
            if name == "eps_grayscale_conversion":
                chk = {c["metric"]: c for c in preflight["checks"]}
                check(name + ": color mode grayscale",
                      chk.get("color_mode", {}).get("measured") == "GRAYSCALE",
                      str(chk.get("color_mode")))
            if name == "eps_transparency_fails_honestly":
                chk = {c["metric"]: c for c in preflight["checks"]}
                check(name + ": transparency false measured",
                      chk.get("transparency", {}).get("measured") is False,
                      str(chk.get("transparency")))
                check(name + ": transparency check failed",
                      chk.get("transparency", {}).get("pass") is False)
            if name == "pdf_unknown_font_reported":
                check(name + ": uncertified font reported",
                      any("NoSuchFontForSelfTest" in str(x)
                          for x in result.get("uncertainty", [])),
                      str(result.get("uncertainty")))
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)

    print("=" * 64)
    print("export_artwork self-test (version %s)" % VERSION)
    for p in passed:
        print("  PASS  %s" % p)
    for f in failed:
        print("  FAIL  %s" % f)
    if failed:
        print("SELF-TEST FAILED: %d passed, %d failed" % (len(passed), len(failed)))
        return 1
    print("SELF-TEST OK export_artwork %s (%d checks passed)" % (VERSION, len(passed)))
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Export a matplotlib figure to TIFF/PDF/EPS according to a "
                    "technical requirements JSON, measure the output and write "
                    "preflight.json + result.json. Standard library only; "
                    "matplotlib is required at runtime, Pillow is required for "
                    "TIFF, pypdf is optional.",
        epilog="Positional order: requirements.json figure_script.py output_dir. "
               "Example: python export_artwork.py requirements.json figure.py output. "
               "Exit codes: 0 target exported and reports written (inspect "
               "all_pass), 1 hard failure, 2 usage error.",
    )
    ap.add_argument("config", nargs="?", help="technical requirements JSON path")
    ap.add_argument("figure_script", nargs="?",
                    help="figure script defining make_figure() -> matplotlib Figure")
    ap.add_argument("output_dir", nargs="?",
                    help="output directory for the exported file, preflight.json and result.json")
    ap.add_argument("--case-id", default=None,
                    help="override case_id (otherwise read from requirements/case.json)")
    ap.add_argument("--case-file", default=None,
                    help="explicit case.json path used for case_id/output_contract discovery")
    ap.add_argument("--self-test", action="store_true",
                    help="run the built-in end-to-end self-test and exit")
    ap.add_argument("--version", action="store_true",
                    help="print version and exit")
    args = ap.parse_args(argv)
    if args.version:
        print("export_artwork %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    if not args.config or not args.figure_script or not args.output_dir:
        ap.error("config, figure_script and output_dir are all required "
                 "(or use --self-test)")
    return run_export(args.config, args.figure_script, args.output_dir,
                      case_id=args.case_id, case_file=args.case_file,
                      verbose=True)


if __name__ == "__main__":
    sys.exit(main())
