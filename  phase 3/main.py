# Start here to follow a normal parking session. Each running copy needs exclusive access to its
# data folder. Once that folder is locked, the console controller takes over until the operator
# quits.

"""Run the Smart Campus Parking System console."""
from pathlib import Path
from scps import ParkingError
from scps.console_controller import run

if __name__ == "__main__":
    import argparse
    from setup_program import ensure_dependencies

    ensure_dependencies()
    from scps.storage import InstanceLock

    # Keep the data directory configurable for isolated tests and demonstrations.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data-dir", default=str(Path(__file__).resolve().parent / ".data")
    )
    args = parser.parse_args()
    directory = Path(args.data_dir).resolve()
    try:
        with InstanceLock(directory / "program.lock"):
            run(directory)
    except (ParkingError, OSError) as error:
        print("Could not start SCPS:", error)
        raise SystemExit(1)
