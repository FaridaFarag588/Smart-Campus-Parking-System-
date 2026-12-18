# Run this file to demonstrate checking a vehicle at the gate and recording the decision. It
# selects one scenario from scps/scenarios.py. The printed steps describe the outcomes checked
# by that scenario.

"""Runnable program for sequence 04 gate."""

from pathlib import Path
import json
import sys

# Running this file directly must also expose the shared project package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scps.scenarios import run_program

if __name__ == "__main__":
    from setup_program import ensure_dependencies

    ensure_dependencies()
    print(json.dumps(run_program("sequence_04_gate"), ensure_ascii=False, indent=2))
