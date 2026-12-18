# Run this file to demonstrate the relationships and operations specified by the original
# design. It selects one scenario from scps/scenarios.py. The printed steps describe the
# outcomes checked by that scenario.

"""Runnable program for use case diagram."""

from pathlib import Path
import json
import sys

# Running this file directly must also expose the shared project package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scps.scenarios import run_program

if __name__ == "__main__":
    from setup_program import ensure_dependencies

    ensure_dependencies()
    print(json.dumps(run_program("use_case_diagram"), ensure_ascii=False, indent=2))
