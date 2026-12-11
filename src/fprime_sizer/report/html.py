"""Self-contained interactive HTML report (works offline: all JS/CSS inlined)."""

from __future__ import annotations

import json
from importlib import resources

from jinja2 import Environment, select_autoescape

from ..analysis import Result
from . import json_out

_VENDOR = ["cytoscape.min.js", "layout-base.js", "cose-base.js", "cytoscape-fcose.js"]


def _static(name: str) -> str:
    return resources.files("fprime_sizer.report").joinpath("static", name).read_text(encoding="utf-8")


def render(result: Result) -> str:
    data = json_out.to_dict(result)
    payload = json.dumps(data, default=str).replace("</", "<\\/")
    env = Environment(autoescape=select_autoescape(["html"]))
    tmpl = env.from_string(resources.files("fprime_sizer.report").joinpath("templates", "report.html.j2").read_text(encoding="utf-8"))
    vendor = "\n;\n".join(_static(n) for n in _VENDOR).replace("</script", "<\\/script")
    return tmpl.render(title=f"F´ sizing report: {result.deployment.topology}", data_json=payload, vendor_js=vendor,
                       app_js=_static("report.js"), css=_static("report.css"))


def write(result: Result, path: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render(result))
