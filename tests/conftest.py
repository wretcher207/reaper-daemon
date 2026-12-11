"""Shared fixtures for the daemon test suite."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import reaper_mcp  # noqa: E402


@pytest.fixture(autouse=True)
def _no_closed_reaper_shortcut(monkeypatch):
    """Tests fake the bridge with files and no REAPER process, which is exactly
    what the MCP server's closed-REAPER fast path refuses. Off by default so a
    test's result does not depend on whether REAPER is open on this machine;
    the tests for the fast path itself put the real function back."""
    monkeypatch.setattr(reaper_mcp, "_closed_reaper_reply", lambda: None)


@pytest.fixture(autouse=True)
def _no_style_from_the_shell(monkeypatch):
    """A REAPER_DAEMON_STYLE set in the developer's shell must not pick the
    style under test; tests that need one set it themselves."""
    monkeypatch.delenv("REAPER_DAEMON_STYLE", raising=False)


@pytest.fixture
def root(tmp_path):
    """A temp bridge root with the working folders the bridge expects."""
    for d in ("inbox", "outbox", "processing", "bridge"):
        (tmp_path / d).mkdir()
    # The MCP server treats a folder without the bridge script as not installed.
    (tmp_path / "bridge" / "reaper_agent_bridge.lua").write_text("")
    return str(tmp_path)
