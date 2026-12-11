"""The drum taste of the active style (styles/<name>.json, "drums" section).

groovekit.render, humanize.plan_humanize, learn and stamp read their velocity
bands and rules from here instead of hard-coding one musician's kit. The keys:

  kick_vel_min, kick_vel_max   band every kick is held in (render)
  kick_run_band                [lo, hi] a double-bass run starts from, or null
                               to let run kicks follow the section dynamic
  cymbal_shell_boost           multiplier for a cymbal struck with a shell
  role_curve                   {role: multiplier} (closed hats softer, etc.)
  no_repeat                    enforce the golden rule (goldenrule.py): no drum
                               repeats a velocity on consecutive hits
  no_repeat_render_gap         gap render() pulls same-pitch neighbours apart by
  no_repeat_gap                gap humanize separates same-pitch neighbours by
  soft_ceiling                 render: a velocity past (band top - this) bends
                               toward the top instead of clamping flat; null =
                               hard clamp
  left_foot                    "alternate": every other kick hit is the left
                               foot (and lifts the hat pedal for that bar);
                               "runs": only fast consecutive kicks alternate
  family_band                  {family: [center, lo, hi]} for humanize
  voice_profiles               {map name: {...}} per-kit bands (see metal.json)

styles/metal.json holds the original values, so every render and humanize under
it is the same as before styles existed. The module constants in groovekit and
humanize (KICK_VEL_MAX, VOICE_PROFILE, FAMILY_BAND, ...) keep those values for
code that imports them, and are the fallback when styles.py is not reachable
(the skill copied out of the repo).
"""
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]


def _styles():
    try:
        import styles
    except ImportError:
        if str(_REPO) not in sys.path:
            sys.path.append(str(_REPO))
        try:
            import styles
        except ImportError:
            return None
    return styles


def _fallback():
    from .groovekit import (KICK_VEL_MAX, KICK_VEL_MIN, KICK_RUN_BAND,
                            VOICE_PROFILE, HAT_CURVE, CYMBAL_SHELL_BOOST)
    from .humanize import FAMILY_BAND
    return {"kick_vel_min": KICK_VEL_MIN, "kick_vel_max": KICK_VEL_MAX,
            "kick_run_band": KICK_RUN_BAND, "cymbal_shell_boost": CYMBAL_SHELL_BOOST,
            "role_curve": dict(HAT_CURVE), "no_repeat": True,
            "no_repeat_render_gap": 4, "no_repeat_gap": 3, "soft_ceiling": None,
            "left_foot": "alternate",
            "family_band": dict(FAMILY_BAND), "voice_profiles": VOICE_PROFILE}


def _tuples(value):
    """JSON lists -> tuples, one level into dicts (bands are compared as pairs)."""
    if isinstance(value, list):
        return tuple(value)
    if isinstance(value, dict):
        return {k: _tuples(v) for k, v in value.items()}
    return value


def drums(style=None):
    """The drum section of `style` (else the active style), normalized."""
    mod = _styles()
    if mod is None:
        return _fallback()
    raw = mod.section("drums", name=style)
    base = _fallback()
    out = {}
    for key, default in base.items():
        v = raw.get(key, default)
        if key == "voice_profiles":
            v = {m: _tuples(p) for m, p in v.items()}
        else:
            v = _tuples(v)
        out[key] = v
    return out


def name(style=None):
    mod = _styles()
    if mod is None:
        return "metal"
    return style or mod.active_name()
