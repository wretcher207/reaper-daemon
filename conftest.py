"""Shared by every test folder: the style under test never comes from this
machine's own bridge/bridge_config.json (the owner's says "metal"; CI has none).
Tests that need a style set REAPER_DAEMON_STYLE or pass a bridge root."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import styles  # noqa: E402


@pytest.fixture(autouse=True)
def _style_ignores_this_machines_config(monkeypatch, tmp_path_factory):
    monkeypatch.setattr(styles, "ROOT", str(tmp_path_factory.mktemp("no-style-config")))
