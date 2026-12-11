"""Style presets (styles.py) and the `reaperd.py style` command."""

import json
import os
import sys

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import reaperd  # noqa: E402
import styles  # noqa: E402

CONFIG = '{"poll_interval_seconds": 0.25, "bridge_root": "C:\\\\x", "allow_risk_level_3": false, "allow_audio_writes": true}'


def cfg_path(root):
    return os.path.join(root, "bridge", "bridge_config.json")


def run_style(root, *argv):
    return reaperd.main(["--bridge-root", root, "style", *argv])


def test_shipped_styles():
    assert {"neutral", "metal"} <= set(styles.names())
    neutral, metal = styles.load("neutral"), styles.load("metal")
    assert neutral["instructions"] == "" and neutral["song_history"] is False
    assert neutral["defaults"] == {}
    assert metal["song_history"] is True
    assert metal["instructions"].startswith("HARD RULE: Composing is MANDATORY-workflow")
    assert metal["defaults"]["guitar_map"] == "argent_e"


def test_active_style_resolution(root, monkeypatch):
    assert styles.active_name(root) == "neutral"
    with open(cfg_path(root), "w", encoding="utf-8") as f:
        f.write('{"style": "metal"}')
    assert styles.active_name(root) == "metal"
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "neutral")
    assert styles.active_name(root) == "neutral"


def test_style_cli_shows_active_and_lists(root, capsys):
    assert run_style(root) == 0
    out = capsys.readouterr().out
    assert out.startswith("active: neutral")
    assert "* neutral:" in out and "  metal:" in out


def test_style_cli_switch_keeps_every_other_key_and_the_one_line_form(root, capsys):
    with open(cfg_path(root), "w", encoding="utf-8") as f:
        f.write(CONFIG)
    assert run_style(root, "metal") == 0
    text = open(cfg_path(root), encoding="utf-8").read()
    assert "\n" not in text  # it was one line, it stays one line
    data = json.loads(text)
    assert list(data) == ["poll_interval_seconds", "bridge_root", "allow_risk_level_3",
                          "allow_audio_writes", "style"]
    assert data["bridge_root"] == "C:\\x" and data["allow_audio_writes"] is True
    assert data["style"] == "metal"
    assert styles.active_name(root) == "metal"
    assert run_style(root, "neutral") == 0
    assert json.loads(open(cfg_path(root), encoding="utf-8").read())["style"] == "neutral"


def test_style_cli_keeps_indent_and_bom(root):
    with open(cfg_path(root), "w", encoding="utf-8") as f:
        f.write("\ufeff" + json.dumps({"a": 1, "style": "neutral"}, indent=4) + "\n")
    assert run_style(root, "metal") == 0
    text = open(cfg_path(root), encoding="utf-8").read()
    assert text == "\ufeff" + json.dumps({"a": 1, "style": "metal"}, indent=4) + "\n"


def test_style_cli_refuses_unknown_names_and_leaves_the_file(root, capsys):
    with open(cfg_path(root), "w", encoding="utf-8") as f:
        f.write(CONFIG)
    assert run_style(root, "polka") == 1
    assert "no style named 'polka'" in capsys.readouterr().err
    assert open(cfg_path(root), encoding="utf-8").read() == CONFIG


def test_style_cli_refuses_to_overwrite_a_broken_config(root, capsys):
    with open(cfg_path(root), "w", encoding="utf-8") as f:
        f.write("{not json")
    assert run_style(root, "metal") == 1
    assert open(cfg_path(root), encoding="utf-8").read() == "{not json"


def test_style_cli_starts_a_missing_config_from_the_bridge_defaults(root):
    assert run_style(root, "metal") == 0
    data = json.loads(open(cfg_path(root), encoding="utf-8").read())
    assert data["style"] == "metal" and data["poll_interval_seconds"] == 0.25


@pytest.mark.parametrize("style,expect_map", [("metal", "argent_e"), ("neutral", None)])
def test_style_defaults_fill_and_fail(root, monkeypatch, style, expect_map):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", style)
    filled, err = reaperd.style_defaults(root, "shred", {"map": None, "bass_map": None},
                                         required=("map",))
    assert filled["map"] == expect_map
    if expect_map:
        assert err is None and filled["bass_map"] == "nolly_e"
    else:
        assert "shred: no map given" in err and "style metal" in err


def test_style_bass_map_only_pairs_with_the_style_guitar_map(root, monkeypatch):
    monkeypatch.setenv("REAPER_DAEMON_STYLE", "metal")
    filled, err = reaperd.style_defaults(root, "shred", {"map": "argent_csharp",
                                                         "bass_map": None})
    assert err is None and filled["bass_map"] is None  # the engine pairs it


@pytest.mark.parametrize("style,required", [("metal", True), ("neutral", False)])
def test_song_history_is_required_by_the_style(monkeypatch, style, required):
    sys.path.insert(0, os.path.join(REPO, "skills", "composing-workflow"))
    from composer import history
    monkeypatch.setenv("REAPER_DAEMON_STYLE", style)
    assert history.required() is required
