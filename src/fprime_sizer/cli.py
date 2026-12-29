"""Command line interface: ``fprime-sizer analyze <deployment-dir>``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

from rich.console import Console
from rich.markup import escape

from . import __version__, baseline, events, provenance, telemetry
from .analysis import analyze
from .fpp_loader import FppError, load
from .hints import Options, load_hints, parse_size
from .project import discover
from .report import html, json_out, text


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fprime-sizer", description="Analyze queue, buffer and table sizing of an F´ deployment.")
    p.add_argument("--version", action="version", version=f"fprime-sizer {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("analyze", help="analyze a deployment")
    a.add_argument("deployment", help="deployment directory (the one holding Top/)")
    a.add_argument("--topology", help="qualified topology name, if the deployment defines several")
    a.add_argument("--fprime-root", help="F´ framework checkout (default: from settings.ini or lib/fprime)")
    a.add_argument("--project-root", help="project root (default: from settings.ini)")
    a.add_argument("--config-dir", help="project config dir overriding F´ default/config")
    a.add_argument("--build-dir", help="configured F´ build directory (fprime-util generate): read the configuration and FPP "
                                       "inputs as built (default: the project's build-fprime-automatic-<toolchain>, if present)")
    a.add_argument("--no-build-dir", action="store_true", help="analyze the source tree only, even if a build directory exists")
    a.add_argument("--lib", action="append", default=[], help="extra library directory with FPP (repeatable)")
    a.add_argument("--exclude", action="append", default=[], help="glob of .fpp files to skip (repeatable)")
    a.add_argument("--no-prune", action="store_true", help="analyze every .fpp file found instead of only those the deployment reaches")
    a.add_argument("--fpp", action="append", default=[], help="extra .fpp file to include (repeatable)")
    a.add_argument("--telemetry", "-t", action="append", default=[],
                   help="GDS log dir or channel.log/CSV file (repeatable); a directory's event.log is read too")
    a.add_argument("--events", "-e", action="append", default=[], help="GDS event.log/CSV file or log dir (repeatable)")
    a.add_argument("--hints", help="TOML hints file refining the sizing model")
    a.add_argument("--margin", type=float, help="safety factor applied to estimates (default 1.25)")
    a.add_argument("--ram-budget", metavar="SIZE", help="RAM the target has for the sized resources, e.g. 512K or 2MiB: "
                   "an estimate above it is an error (M014), within 10%% of it a warning (M015)")
    a.add_argument("--base-rate-hz", type=float, help="rate of the rate group driver tick (default: assume 1 Hz)")
    a.add_argument("--html", metavar="FILE", help="write an interactive HTML report")
    a.add_argument("--json", metavar="FILE", help="write the full analysis as JSON")
    a.add_argument("--baseline", metavar="FILE", help="earlier --json or --html report to compare with: marks new, changed and resolved findings")
    a.add_argument("--fail-on", choices=["error", "warning", "never"], default="error",
                   help="exit non-zero when findings of this severity or worse exist (default: error); "
                        "with --baseline, only new or worsened findings count")
    a.add_argument("--no-provenance", action="store_true", help="do not record the git commit, tag and uncommitted edits of the sources read")
    a.add_argument("-v", "--verbose", action="store_true", help="print every sized item, not only findings")
    a.add_argument("-q", "--quiet", action="store_true", help="no terminal report")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    con = Console(stderr=False)
    err = Console(stderr=True)
    try:
        opts = load_hints(args.hints, Options())
        if args.margin is not None:
            opts.margin = args.margin
        if args.base_rate_hz is not None:
            opts.base_rate_hz = args.base_rate_hz
        if args.ram_budget is not None:
            opts.ram_budget = parse_size(args.ram_budget)
        if args.build_dir and args.no_build_dir:
            raise ValueError("--build-dir and --no-build-dir exclude each other")
        layout = discover(args.deployment, args.fprime_root, args.project_root, args.config_dir, args.lib,
                          build_dir=args.build_dir, auto_build_dir=not args.no_build_dir)
        if layout.fprime_root is None:
            err.print("[yellow]warning:[/] F´ framework not found; pass --fprime-root (analysis will likely fail)")
        dep = load(layout, args.topology, args.exclude, args.fpp, prune_unused=not args.no_prune)
        tel = telemetry.load(args.telemetry) if args.telemetry else None
        events.find_files(args.events)  # raises for a missing --events path
        ev_paths = args.events + [p for p in args.telemetry if Path(p).is_dir()]  # a GDS log dir holds event.log too
        evs = events.load(ev_paths, strict=False) if ev_paths else None
        if not args.no_provenance:
            dep.provenance = provenance.collect([*dep.inputs, *([args.hints] if args.hints else [])])
        result = analyze(dep, opts, tel, evs)
        if args.baseline:
            base = baseline.load(args.baseline)
            other = (base.get("deployment") or {}).get("topology")
            if other and other != dep.topology:
                err.print(f"[yellow]warning:[/] baseline {args.baseline} is topology {other}, this run is {dep.topology}")
            result.comparison = baseline.compare(result.findings, base, args.baseline)
    except (FppError, FileNotFoundError, ValueError) as e:
        err.print("[bold red]error:[/]", escape(str(e)))
        return 2

    if not args.quiet:
        text.render(result, con, verbose=args.verbose)
    if args.json:
        json_out.write(result, args.json)
        if not args.quiet:
            con.print(f"JSON written to {args.json}")
    if args.html:
        html.write(result, args.html)
        if not args.quiet:
            con.print(f"HTML report written to {args.html}")

    if args.fail_on == "never":
        return 0
    if result.comparison is not None:
        return 1 if result.comparison.new_at_or_above(args.fail_on) else 0
    counts = result.counts()
    if args.fail_on == "error" and counts["error"]:
        return 1
    if args.fail_on == "warning" and (counts["error"] or counts["warning"]):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
