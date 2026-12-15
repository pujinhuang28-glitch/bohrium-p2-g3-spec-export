#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G3 preflight_artwork.py - independently re-measure an exported artwork file
against a technical requirements JSON and print/emit the preflight report.

This is the readable, standalone companion to export_artwork.py.  It reads the
real file bytes (TIFF IFD tags + optional Pillow, PDF pypdf + raw fallback, EPS
PostScript parser), never the export settings, and writes the same checks
structure used by preflight.json.

Usage:
    python preflight_artwork.py requirements.json artwork.tif
    python preflight_artwork.py requirements.json artwork.tif --out preflight.json

Exit codes:
    0  all checks pass
    1  input/config could not be read
    2  report produced but not all checks pass (or artwork missing)
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
import tempfile
import shutil
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artwork_core as core  # noqa: E402

VERSION = core.VERSION


def evaluate(config_path, artwork_path, out_path=None, verbose=True):
    """Measure artwork and return (exit_code, preflight_dict)."""
    try:
        raw = core.read_json_file(config_path)
        req = core.normalize_requirements(raw, source=config_path)
    except Exception as exc:
        print("ERROR: cannot read requirements JSON: %s" % exc, file=sys.stderr)
        return 1, None
    meas = core.measure_file(artwork_path, expected_format=req.get("format"))
    preflight = core.build_preflight(req, meas, applied=None)
    if out_path:
        try:
            core.write_json(out_path, preflight)
        except Exception as exc:
            print("ERROR: cannot write %s: %s" % (out_path, exc), file=sys.stderr)
            return 1, preflight
    if verbose:
        print(json.dumps(preflight, ensure_ascii=False, indent=2, default=str))
    code = 0 if preflight.get("all_pass") else 2
    return code, preflight


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

_MIN_EPS = """%!PS-Adobe-3.0 EPSF-3.0
%%Creator: preflight self-test
%%BoundingBox: 0 0 144 108
%%HiResBoundingBox: 0.000000 0.000000 144.000000 108.000000
%%EndComments
%%BeginProlog
/f 10 dict def
/FontType 42 def
/FontName /TestFont def
/sfnts [<00010000>] def
%%EndProlog
0.2 0.4 0.6 setrgbcolor
0.5 setgray
(hello) show
%%EOF
"""


def self_test():
    passed = []
    failed = []
    tmp = Path(tempfile.mkdtemp(prefix="g3_preflight_selftest_"))

    def check(name, cond, detail=""):
        if cond:
            passed.append(name)
        else:
            failed.append("%s%s" % (name, (": " + detail) if detail else ""))

    try:
        eps = tmp / "demo.eps"
        eps.write_text(_MIN_EPS, encoding="ascii")
        cfg = tmp / "req_eps.json"
        cfg.write_text(json.dumps({
            "case_id": "preflight-selftest-eps",
            "file_name": "demo.eps", "format": "EPS",
            "physical_size": [2.0, 1.5], "color_mode": "RGB",
            "font_embedded": True, "transparency": False,
            "line_width": 1.0, "max_file_size_mb": 1,
        }), encoding="utf-8")
        out = tmp / "preflight.json"
        code, pf = evaluate(cfg, eps, out, verbose=False)
        check("EPS report exit 0", code == 0, "code=%s" % code)
        check("EPS report written", out.is_file())
        if pf:
            metrics = {c["metric"]: c for c in pf["checks"]}
            check("EPS all_pass", pf["all_pass"] is True, str(pf["checks"]))
            check("EPS format measured", metrics["format"]["measured"] == "EPS")
            check("EPS physical size measured",
                  abs(metrics["physical_size"]["measured"][0] - 2.0) < 1e-6)
            check("EPS font embedded measured",
                  metrics["font_embedded"]["measured"] is True)
            check("EPS transparency measured",
                  metrics["transparency"]["measured"] is False)
            check("EPS readable", metrics["readable"]["measured"] is True)

        # transparency requirement on EPS must fail honestly
        cfg2 = tmp / "req_eps_trans.json"
        cfg2.write_text(json.dumps({
            "file_name": "demo.eps", "format": "EPS",
            "physical_size": [2.0, 1.5], "transparency": True,
        }), encoding="utf-8")
        code2, pf2 = evaluate(cfg2, eps, verbose=False)
        check("EPS transparency fails exit 2", code2 == 2, "code=%s" % code2)
        if pf2:
            tr = {c["metric"]: c for c in pf2["checks"]}.get("transparency", {})
            check("EPS transparency measured false",
                  tr.get("measured") is False and tr.get("pass") is False,
                  str(tr))
            check("EPS transparency all_pass false", pf2["all_pass"] is False)

        # missing artwork gives a truthful failing report (not a crash)
        code3, pf3 = evaluate(cfg, tmp / "missing.eps", verbose=False)
        check("missing artwork exit 2", code3 == 2, "code=%s" % code3)
        if pf3:
            check("missing artwork readable false",
                  {c["metric"]: c for c in pf3["checks"]}.get(
                      "readable", {}).get("measured") is False)

        # optional TIFF via Pillow
        try:
            from PIL import Image
            tif = tmp / "demo.tif"
            Image.new("RGB", (120, 90), (200, 40, 50)).save(
                str(tif), format="TIFF", dpi=(300, 300), compression="tiff_lzw")
            cfg4 = tmp / "req_tif.json"
            cfg4.write_text(json.dumps({
                "file_name": "demo.tif", "format": "TIFF", "dpi": 300,
                "physical_size": [0.4, 0.3], "color_mode": "RGB",
                "compression": "LZW", "transparency": False,
                "font_embedded": True, "max_file_size_mb": 1,
            }), encoding="utf-8")
            code4, pf4 = evaluate(cfg4, tif, verbose=False)
            check("TIFF report exit 0", code4 == 0, "code=%s" % code4)
            if pf4:
                m = {c["metric"]: c for c in pf4["checks"]}
                check("TIFF dpi measured", m["dpi"]["measured"] == 300,
                      str(m.get("dpi")))
                check("TIFF color mode measured",
                      m["color_mode"]["measured"] == "RGB")
                check("TIFF compression measured",
                      m["compression"]["measured"] == "LZW")
                check("TIFF size measured",
                      abs(m["physical_size"]["measured"][0] - 0.4) < 1e-4,
                      str(m.get("physical_size")))
        except ImportError:
            passed.append("TIFF check skipped (Pillow unavailable)")
    finally:
        shutil.rmtree(str(tmp), ignore_errors=True)

    print("=" * 64)
    print("preflight_artwork self-test (version %s)" % VERSION)
    for p in passed:
        print("  PASS  %s" % p)
    for f in failed:
        print("  FAIL  %s" % f)
    if failed:
        print("SELF-TEST FAILED: %d passed, %d failed" % (len(passed), len(failed)))
        return 1
    print("SELF-TEST OK preflight_artwork %s (%d checks passed)"
          % (VERSION, len(passed)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Independently re-measure an exported artwork file against "
                    "a technical requirements JSON and emit the preflight report "
                    "as JSON (same checks structure as preflight.json).",
        epilog="Exit codes: 0 all checks pass; 1 cannot read config/write output; "
               "2 report produced but not all checks pass. Example: "
               "python preflight_artwork.py requirements.json artwork.tif --out "
               "preflight.json",
    )
    ap.add_argument("config", nargs="?",
                    help="technical requirements JSON path")
    ap.add_argument("artwork", nargs="?",
                    help="exported artwork file to measure (TIFF/PDF/EPS)")
    ap.add_argument("--out", default=None,
                    help="also write the preflight JSON report to this path")
    ap.add_argument("--self-test", action="store_true",
                    help="run the built-in self-test and exit")
    ap.add_argument("--version", action="store_true",
                    help="print version and exit")
    args = ap.parse_args(argv)
    if args.version:
        print("preflight_artwork %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    if not args.config or not args.artwork:
        ap.error("config and artwork are required (or use --self-test)")
    code, _ = evaluate(args.config, args.artwork, args.out)
    return code


if __name__ == "__main__":
    sys.exit(main())
