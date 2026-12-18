"""Open this file in a Python IDE, or run python "RUN ME.py" in a terminal."""

import os
from pathlib import Path
import runpy
import sys

PROJECT = Path(__file__).resolve().parent
OPTIONS = {
    "1": ("Parking application", "main.py"),
    "2": ("Automated tests and results", "run_automated_tests.py"),
}


def main():
    print("\n" + "=" * 72)
    print("  SMART CAMPUS PARKING")
    print("=" * 72)
    for number, (label, _) in OPTIONS.items():
        print(f"  {number}. {label}")
    print("  0. Exit")
    print("-" * 72)
    print("  Option 1 opens the parking application.")
    print("  Example login     student")
    print("  Demo password     Campus-demo-2026")
    print("  Option 2 runs all tests and saves a result file in output.")
    print("  Example           type 2, then press Enter.")
    print("=" * 72)

    while True:
        choice = input("\nYour choice [1 / 2 / 0]: ").strip()
        if choice == "0":
            print("\nProgram closed. Goodbye.")
            return
        if choice in OPTIONS:
            break
        print("Please enter 1, 2 or 0, then press Enter.")

    # Editors can start Python in another folder. Resolve imports and relative
    # files from the project, while keeping the editor's own interactive console.
    target = PROJECT / OPTIONS[choice][1]
    previous_folder = Path.cwd()
    previous_arguments = sys.argv
    previous_search_path = sys.path[:]
    try:
        print("\nOpening " + OPTIONS[choice][0] + "...", flush=True)
        os.chdir(PROJECT)
        sys.path.insert(0, str(PROJECT))
        sys.argv = [str(target)]
        runpy.run_path(str(target), run_name="__main__")
    finally:
        # Some IDEs reuse a Python session after Run finishes.
        os.chdir(previous_folder)
        sys.argv = previous_arguments
        sys.path[:] = previous_search_path


if __name__ == "__main__":
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        print("Launcher closed.")
