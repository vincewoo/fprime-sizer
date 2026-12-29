#!/usr/bin/env python3
"""Regenerate the example reports from an F´ checkout.

    python examples/make_examples.py /path/to/fprime [OUTPUT_DIR]

OUTPUT_DIR defaults to this examples/ directory.

* ref-report.html: F´'s TestDeploymentsProject/Ref as-is (static analysis).
* ref-undersized-report.html: a copy of Ref with deliberate sizing mistakes, analyzed
  together with SYNTHETIC telemetry (examples/synthetic-channel.log) and SYNTHETIC GDS events
  (examples/synthetic-event.log) to show the telemetry- and event-driven checks, a RAM budget check (1920 KiB) and SYNTHETIC stack measurements
  (examples/synthetic-stack-hints.toml). It does not describe a real run.
"""

import re
import shutil
import sys
import tempfile
from pathlib import Path

from fprime_sizer.cli import main

HERE = Path(__file__).parent

# (file relative to the F´ root, regex, replacement)
MISTAKES = [
    ("Svc/Subtopologies/ComCcsds/ComCcsdsConfig/ComCcsdsConfig.fpp", r"commsBuffSize\s*=\s*2048", "commsBuffSize         = 512"),
    ("Svc/Subtopologies/ComCcsds/ComCcsdsConfig/ComCcsdsConfig.fpp", r"commsFileBuffSize\s*=\s*3000", "commsFileBuffSize     = 768"),
    ("Svc/Subtopologies/ComCcsds/ComCcsdsConfig/ComCcsdsConfig.fpp", r"commsFileBuffCount\s*=\s*30", "commsFileBuffCount    = 8"),
    ("Svc/Subtopologies/ComCcsds/ComCcsdsConfig/ComCcsdsConfig.fpp", r"tlm\s*=\s*500", "tlm         = 12"),
    ("Svc/Subtopologies/CdhCore/CdhCoreConfig/CdhCoreConfig.fpp", r"(health\s*=\s*)25", r"\g<1>8"),
    ("default/config/TlmChanImplCfg.hpp", r"TLMCHAN_HASH_BUCKETS = 500", "TLMCHAN_HASH_BUCKETS = 150"),
    ("TestDeploymentsProject/Ref/Top/instances.fpp", r"priority 43", "priority 40"),
]


def patch(root: Path) -> None:
    for rel, pat, rep in MISTAKES:
        f = root / rel
        text = f.read_text()
        new, n = re.subn(pat, rep, text, count=1)
        if not n:
            raise SystemExit(f"pattern {pat!r} not found in {rel}")
        f.write_text(new)


def run(fprime: Path, out: Path) -> None:
    ref = fprime / "TestDeploymentsProject" / "Ref"
    main(["analyze", str(ref), "--html", str(out / "ref-report.html"), "--fail-on", "never", "-q", "--no-build-dir"])
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "fprime"
        shutil.copytree(fprime, copy, ignore=shutil.ignore_patterns(".git", "build-*", "docs"))
        patch(copy)
        main(["analyze", str(copy / "TestDeploymentsProject" / "Ref"), "--telemetry", str(HERE / "synthetic-channel.log"),
              "--events", str(HERE / "synthetic-event.log"),
              "--base-rate-hz", "10", "--ram-budget", "1920K", "--hints", str(HERE / "synthetic-stack-hints.toml"), "--html", str(out / "ref-undersized-report.html"), "--fail-on", "never", "-q", "--no-build-dir"])


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit(__doc__)
    out = Path(sys.argv[2]).resolve() if len(sys.argv) == 3 else HERE
    out.mkdir(parents=True, exist_ok=True)
    run(Path(sys.argv[1]).resolve(), out)
    print("wrote", out / "ref-report.html", "and", out / "ref-undersized-report.html")
