from fprime_sizer import config_headers
from conftest import MINI


def test_read_config_with_fpp_fallback():
    values, sources = config_headers.read_config([MINI / "project" / "config"], lambda n: {"FW_COM_BUFFER_MAX_SIZE": 512}.get(n))
    assert values["BUFFERMGR_MAX_NUM_BINS"] == 1
    assert values["CMD_DISPATCHER_DISPATCH_TABLE_SIZE"] == 20
    assert values["TLMCHAN_HASH_BUCKETS"] == 128
    assert values["SOME_DERIVED"] == 40
    assert values["MINI_DEFINE"] == 7
    assert "MINI_CFG_HPP_" not in values
    assert sources["BUFFERMGR_MAX_NUM_BINS"].endswith("MiniCfg.hpp")


def test_project_overrides_default(tmp_path):
    default = tmp_path / "default"
    project = tmp_path / "project"
    default.mkdir()
    project.mkdir()
    (default / "A.hpp").write_text("enum { X = 1, Y = 2 };")
    (project / "A.hpp").write_text("enum { X = 5 };")
    values, _ = config_headers.read_config([project, default], lambda n: None)
    # F´ replaces the whole file: Y is not merged in from the default A.hpp.
    assert values["X"] == 5 and "Y" not in values
