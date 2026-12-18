# Each numbered choice corresponds to an original design diagram. Choosing one runs its
# demonstration and prints the decisions it observed. The --all option repeats this for every
# diagram.

"""Select or execute the runnable original-diagram programs."""

import argparse
import json
from scps.scenarios import PROGRAMS, run_program


def main():
    from setup_program import ensure_dependencies

    ensure_dependencies()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--diagram", choices=sorted(PROGRAMS))
    args = parser.parse_args()
    if args.all:
        selected = list(PROGRAMS)
    elif args.diagram:
        selected = [args.diagram]
    else:
        for i, (name, (title, _)) in enumerate(PROGRAMS.items(), 1):
            print(f"{i}. {title} ({name})")
        value = input("Diagram number (e.g. 1 for the first diagram): ")
        if not value.isdigit() or not 1 <= int(value) <= len(PROGRAMS):
            parser.error("Select a listed number.")
        selected = [list(PROGRAMS)[int(value) - 1]]
    for name in selected:
        print(json.dumps(run_program(name), ensure_ascii=False, indent=2))


# Allow importing the runner without starting an interactive menu.
if __name__ == "__main__":
    main()
