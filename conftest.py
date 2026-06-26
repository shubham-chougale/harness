import sys
from pathlib import Path

# Make the harness root importable so all modules resolve correctly
sys.path.insert(0, str(Path(__file__).parent))
