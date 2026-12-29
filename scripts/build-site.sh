#!/usr/bin/env bash
# Assemble the GitHub Pages site (user guide + example reports) in _site/.
#
#   scripts/build-site.sh                    # use the committed examples/*.html
#   scripts/build-site.sh /path/to/fprime    # regenerate the example reports from that F´ checkout
#
# Preview locally with:  python -m http.server -d _site
set -euo pipefail

repo="$(cd "$(dirname "$0")/.." && pwd)"
out="${SITE_DIR:-$repo/_site}"

rm -rf "$out"
mkdir -p "$out/examples"
cp -R "$repo/docs/." "$out/"
cp "$repo/examples/synthetic-channel.log" "$repo/examples/synthetic-event.log" "$out/examples/"

if [ $# -ge 1 ]; then
  python "$repo/examples/make_examples.py" "$1" "$out/examples"
else
  cp "$repo/examples/ref-report.html" "$repo/examples/ref-undersized-report.html" "$out/examples/"
fi

echo "site written to $out"
