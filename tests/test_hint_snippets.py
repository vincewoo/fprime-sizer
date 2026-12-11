import sys

import pytest

from fprime_sizer.analysis import analyze
from fprime_sizer.hints import Options, load_hints

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


def _paste(tmp_path, *snippets):
    """Write snippets to a hints file the way a user would paste them, one after another."""
    sections: dict[str, list[str]] = {}
    for s in snippets:
        head, _, body = s.partition("\n")
        sections.setdefault(head.split("#")[0].strip(), []).append(body)
    p = tmp_path / "hints.toml"
    p.write_text("\n".join(f"{name}\n" + "\n".join(bodies) for name, bodies in sections.items()) + "\n")
    return str(p)


def test_every_finding_has_a_snippet_that_parses(mini_deployment):
    r = analyze(mini_deployment)
    assert r.findings
    for f in r.findings:
        assert f.hint and tomllib.loads(f.hint), f.rule


def test_ignore_snippet_silences_only_that_rule_on_that_target(tmp_path, mini_deployment):
    r = analyze(mini_deployment)
    victim = next(f for f in r.findings if f.hint.startswith("[ignore]"))
    after = analyze(mini_deployment, load_hints(_paste(tmp_path, victim.hint)))
    gone = {(f.rule, f.target) for f in r.findings} - {(f.rule, f.target) for f in after.findings}
    assert gone == {(victim.rule, victim.target)}


def test_alloc_snippet_answers_an_unknown_request_size(tmp_path):
    from test_uart_allocation import _uart_dep

    d = _uart_dep("VxWorksDrv.VxWorksUartDriver", None, bin_size=256)
    unknown = next(f for f in analyze(d).findings if f.rule == "B005")
    assert unknown.hint.startswith("[alloc]") and '"App.uart" = 256' in unknown.hint
    fixed = unknown.hint.replace("= 256", "= 512")  # the user replaces the placeholder with the real size
    rules = {f.rule for f in analyze(d, load_hints(_paste(tmp_path, fixed))).findings}
    assert "B005" not in rules and "B001" in rules  # now known: 512 B does not fit the 256 B bin


def test_malformed_ignore_entry_is_rejected(tmp_path):
    p = tmp_path / "h.toml"
    p.write_text('[ignore]\nfindings = ["Q005"]\n')
    with pytest.raises(ValueError, match="RULE target"):
        load_hints(str(p), Options())
