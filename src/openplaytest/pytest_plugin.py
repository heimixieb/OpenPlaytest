"""Optional pytest integration. Load with pytest -p openplaytest.pytest_plugin."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openplaytest.config import PlaytestConfig
from openplaytest.sdk import PlaytestSession


def pytest_addoption(parser: Any) -> None:
    parser.addoption(
        "--openplaytest-config",
        default="openplaytest.toml",
        help="Default config path for the playtest_session fixture",
    )


def playtest_session(request: Any):
    """Provide a factory for independently managed playtest sessions."""
    default_config = request.config.getoption("--openplaytest-config")

    def make_session(
        config: PlaytestConfig | str | Path | None = None, **kwargs: Any
    ) -> PlaytestSession:
        return PlaytestSession(default_config if config is None else config, **kwargs)

    return make_session


try:
    import pytest
except ModuleNotFoundError as exc:
    if exc.name != "pytest":
        raise
else:
    playtest_session = pytest.fixture(playtest_session)
