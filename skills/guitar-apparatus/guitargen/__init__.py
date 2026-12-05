"""guitargen — humanized virtual-guitar/bass MIDI for the Reaper Daemon.

The guitar-side counterpart to drumgen: tuning maps, a compact riff notation, a
performance engine, and a CC-aware SMF writer. Argent and Umansky keyswitches,
palm-mute bands and pitch offsets come from `composer.artic` (imported by
`maps.py`); Argent mutes with the Mute keyswitch plus note velocity, not the
mod wheel. Double-tracked takes get their width from independent seeds. Rendered files go onto REAPER tracks through the bridge's
`insert_midi_file`, the same path the drum groove uses.
"""
from .maps import get_map, GUITAR_MAPS, BASS_MAPS, SHREDDAGE3_KS, MODWHEEL
from .perform import perform
from .smf import write_smf, parse_smf
from . import riffs

__all__ = ["get_map", "GUITAR_MAPS", "BASS_MAPS", "SHREDDAGE3_KS", "MODWHEEL",
           "perform", "write_smf", "parse_smf", "riffs"]
