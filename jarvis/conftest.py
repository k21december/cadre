import sys
from pathlib import Path

# The optional webhook bridge is loaded through the local service package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "cami"))
