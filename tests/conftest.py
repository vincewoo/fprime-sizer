from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
MINI = FIXTURES / "mini"


@pytest.fixture(scope="session")
def mini_deployment():
    from fprime_sizer.fpp_loader import load
    from fprime_sizer.project import discover

    return load(discover(MINI / "project" / "Deploy"))


@pytest.fixture(scope="session")
def mini_telemetry():
    from fprime_sizer import telemetry

    return telemetry.load([MINI / "logs"])
