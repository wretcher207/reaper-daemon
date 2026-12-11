import json

import pytest

from drumgen import meter
from drumgen.catalog import (GENRE_FAMILIES, OPTIONAL_ROLE_KEYS, ROLE_KEYS,
                             groove_dsl, load_grooves, load_maps)
from drumgen.groovekit import FEEL_CENTER, LANE_ROLE, TIMINGS, build, parse_dsl


def test_four_maps_with_required_roles():
    maps = load_maps()
    assert set(maps) >= {"RS Monarch", "Odeholm Default",
                         "Ultimate Heavy Drums (MDL Tone)", "Sleep Token II by MixWave"}
    for name, m in maps.items():
        for role in ROLE_KEYS:
            assert role in m, f"{name} missing {role}"
            assert 0 <= m[role] <= 127


def test_rs_monarch_known_notes():
    m = load_maps()["RS Monarch"]
    assert m["KICK_R"] == 24 and m["KICK_L"] == 24
    assert m["SNARE"] == 26 and m["RIDE_TIP"] == 62


def test_grooves_count_and_validity():
    # The original metal vocabulary: legacy step-string entries (no "lanes").
    grooves = [g for g in load_grooves() if "lanes" not in g]
    assert len(grooves) == 50  # 38 non-breakdown + 12 breakdown grooves (cymbal lane), 10 categories
    cats = {g["category"] for g in grooves}
    assert len(cats) == 10
    legal_kick, legal_snare = set("KkS-"), set("Ssgf-")  # 'S'-in-kick = ghost kick (Linear Precision)
    legal_cymbal = set("CXprb-")  # china/crash/splash/ride/bell/rest
    for g in grooves:
        assert set(g["kick"]) <= legal_kick, g["name"]
        assert set(g["snare"]) <= legal_snare, g["name"]
        assert len(g["kick"]) == len(g["snare"]), g["name"]
        if "cymbal" in g:  # optional accent lane
            assert set(g["cymbal"]) <= legal_cymbal, g["name"]
            assert len(g["cymbal"]) == len(g["kick"]), g["name"]


def test_breakdown_grooves_have_cymbal_lane():
    grooves = {g["name"]: g for g in load_grooves()}
    we = grooves["World Ending Stomp"]
    assert "cymbal" in we and len(we["cymbal"]) == 32  # 2-bar pattern
    assert we["cymbal"][0] == "X" and we["cymbal"][8] == "C"
    # New chug-rhythm variations
    for name in ["Tight Chug Breakdown", "Gallop Stomp", "Dead Stop Breakdown"]:
        assert name in grooves, f"missing {name}"
        g = grooves[name]
        assert "cymbal" in g, f"{name} missing cymbal lane"
        assert len(g["cymbal"]) == len(g["kick"]), f"{name} cymbal/kick length mismatch"
    # Dead Stop is the 2-bar sparse one
    assert len(grooves["Dead Stop Breakdown"]["kick"]) == 32
    # Caveman Breakdown: 1-bar, crash on every beat, kick on every beat, snare on 4th hit
    caveman = grooves["Caveman Breakdown"]
    assert len(caveman["kick"]) == 16
    assert caveman["snare"][12] == "S"  # snare on beat 4 (the 4th crash hit)
    assert caveman["cymbal"][0] == "X" and caveman["cymbal"][4] == "X"  # crash drives every beat
    # New non-breakdown gap-fillers
    for name in ["2-Step Deathcore", "Fighting Double Bass", "Half-Time Blast",
                 "Blackened Gallop", "Slam Ping"]:
        assert name in grooves, f"missing {name}"
    # Half-Time Blast should default to ride from catalog
    assert grooves["Half-Time Blast"]["power_hand"] == "ride"


# ---- genre grooves (lanes entries) ------------------------------------------

LANE_GROOVES = [g for g in load_grooves() if "lanes" in g]


def test_every_genre_family_has_8_to_12_grooves():
    for family in GENRE_FAMILIES:
        n = sum(1 for g in LANE_GROOVES if g["category"] == family)
        assert 8 <= n <= 12, (family, n)
    assert {g["category"] for g in LANE_GROOVES} == set(GENRE_FAMILIES)
    names = [g["name"] for g in LANE_GROOVES]
    legacy = {g["name"] for g in load_grooves() if "lanes" not in g}
    assert len(names) == len(set(names)) and not set(names) & legacy


@pytest.mark.parametrize("g", LANE_GROOVES, ids=lambda g: g["name"])
def test_lane_groove_schema(g):
    m = meter.parse_meter(g["meter"])
    assert g["dynamic"] in FEEL_CENTER
    lo, hi = g["tempo"]
    assert 40 <= lo <= hi <= 240
    assert g.get("timing", "human") in TIMINGS
    if "swing" in g:
        meter.parse_swing(g["swing"])
        assert g.get("swing_unit", 8) in meter.SWING_UNITS
    grid = g["grid"]
    assert grid >= 1 and g["lanes"]
    lengths = {len(c) for c in g["lanes"].values()}
    for lane, cells in g["lanes"].items():
        assert lane in LANE_ROLE, lane
        assert set(cells) <= set(".xXof"), lane
        assert len(cells) % grid == 0, lane
    assert len(lengths) == 1 and max(lengths) // grid in (1, 2)
    assert m[:2] == (4, 4) or g["meter"] != "4/4"


@pytest.mark.parametrize("style", ["neutral", "metal"])
@pytest.mark.parametrize("g", LANE_GROOVES, ids=lambda g: g["name"])
def test_lane_grooves_render_on_gm(g, style):
    text = groove_dsl(g, map_name="GM Standard", bars=2)
    sec = parse_dsl(text)["sections"][0]
    assert sec["meter"] == meter.parse_meter(g["meter"])
    events, info = build(text, seed=1, style=style)
    assert events and info["bars"] == 2
    assert not [w for w in info["warnings"] if "no note" in w]


def test_legacy_grooves_are_not_converted():
    with pytest.raises(ValueError):
        groove_dsl(load_grooves()[0])


def test_gm_carries_the_optional_percussion_roles_only():
    maps = load_maps()
    assert all(r in maps["GM Standard"] for r in OPTIONAL_ROLE_KEYS)
    for name in ("RS Monarch", "Odeholm Default", "Ultimate Heavy Drums (MDL Tone)",
                 "Sleep Token II by MixWave"):
        assert not set(OPTIONAL_ROLE_KEYS) & set(maps[name]), name
