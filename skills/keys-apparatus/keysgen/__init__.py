"""keysgen: humanized keys, pads, organ, synth and string-section MIDI.

The keys-side counterpart to drumgen and guitargen: a chord-chart parser
(symbols and Roman numerals, any meter), voicings with voice leading inside an
instrument's range, named playing patterns, a seeded humanize whose taste comes
from the active style's "keys" section, and an SMF writer that keeps the time
signature. Rendered files go onto REAPER tracks through the bridge's
`insert_midi_file`, the same path the drum groove and riffs use.
"""
from .chart import parse_chart
from .patterns import PATTERNS, SECTIONS
from .perform import perform, plan
from .smf import parse_smf, write_smf
from .theory import ChartError, parse_chord, parse_meter, parse_range
from .voicing import VOICINGS, Voicer

__all__ = ["parse_chart", "PATTERNS", "SECTIONS", "perform", "plan", "parse_smf",
           "write_smf", "ChartError", "parse_chord", "parse_meter", "parse_range",
           "VOICINGS", "Voicer"]
