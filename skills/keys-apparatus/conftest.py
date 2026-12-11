import sys
from pathlib import Path

# Make `import keysgen` resolve when pytest is invoked from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent))
