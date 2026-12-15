#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""G3 probe_environment.py - report which optional libraries/tools are present
before attempting an export.  Never installs anything and never fails because
an optional component is missing.

Usage:
    python probe_environment.py
    python probe_environment.py --json
    python probe_environment.py --json --out env.json
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import artwork_core as core  # noqa: E402

VERSION = core.VERSION


def _human(env):
    lines = []
    lines.append("python: %s" % env.get("python"))
    lines.append("platform: %s" % env.get("platform"))
    lines.append("libraries:")
    for name, info in (env.get("libraries") or {}).items():
        if info.get("available"):
            lines.append("  %-12s available  %s" % (name, info.get("version")))
        else:
            lines.append("  %-12s MISSING" % name)
    lines.append("tools:")
    for name, path in (env.get("tools") or {}).items():
        lines.append("  %-12s %s" % (name, path or "missing"))
    caps = env.get("capabilities") or {}
    lines.append("capabilities:")
    for name, val in caps.items():
        lines.append("  %-22s %s" % (name, val))
    return "\n".join(lines)


def self_test():
    env = core.probe_environment(refresh=True)
    ok = True
    problems = []
    if not isinstance(env, dict):
        ok = False
        problems.append("probe result is not a dict")
    else:
        for key in ("python", "platform", "libraries", "tools", "capabilities"):
            if key not in env:
                ok = False
                problems.append("missing key: %s" % key)
        if not isinstance(env.get("libraries"), dict):
            ok = False
            problems.append("libraries is not a dict")
        if not isinstance(env.get("tools"), dict):
            ok = False
            problems.append("tools is not a dict")
    # JSON-serialisability is part of the contract
    try:
        json.dumps(env, ensure_ascii=False)
    except Exception as exc:
        ok = False
        problems.append("not JSON serialisable: %s" % exc)
    print("=" * 64)
    print("probe_environment self-test (version %s)" % VERSION)
    if ok:
        print("  PASS  environment probe structure and JSON serialisation")
        print("SELF-TEST OK probe_environment %s" % VERSION)
        return 0
    for p in problems:
        print("  FAIL  %s" % p)
    print("SELF-TEST FAILED probe_environment %s" % VERSION)
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Probe optional libraries (matplotlib, Pillow, pypdf, numpy, "
                    "pandas), external tools (Ghostscript, pdfinfo, pdftoppm, ...) "
                    "and export capabilities; print a human summary or JSON.",
        epilog="This script never installs packages and never changes the "
               "environment. Example: python probe_environment.py --json",
    )
    ap.add_argument("--json", action="store_true",
                    help="print the probe result as JSON")
    ap.add_argument("--out", default=None,
                    help="also write the probe JSON to this path")
    ap.add_argument("--self-test", action="store_true",
                    help="run the built-in self-test and exit")
    ap.add_argument("--version", action="store_true",
                    help="print version and exit")
    args = ap.parse_args(argv)
    if args.version:
        print("probe_environment %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    env = core.probe_environment(refresh=True)
    if args.out:
        try:
            core.write_json(args.out, env)
        except Exception as exc:
            print("ERROR: cannot write %s: %s" % (args.out, exc), file=sys.stderr)
            return 1
    if args.json:
        print(json.dumps(env, ensure_ascii=False, indent=2))
    else:
        print(_human(env))
    return 0


if __name__ == "__main__":
    sys.exit(main())
