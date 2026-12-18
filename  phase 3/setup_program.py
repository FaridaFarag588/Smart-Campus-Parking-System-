# The launchers come here before opening the program or running tests. The first step makes the
# bundled QR library available. The second starts the requested project script with the same
# Python installation.

"""Install the QR renderer locally, then start a chosen diagram program."""

from pathlib import Path
import importlib
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PACKAGES = ROOT / ".packages"


def ensure_dependencies():
    if sys.version_info < (3, 9):
        raise RuntimeError("Python 3.9 or newer is required.")
    sys.path.insert(0, str(PACKAGES))
    try:
        importlib.import_module("qrcode")
    # Install locally only when the bundled dependency cannot be imported.
    except ImportError:
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--target",
                str(PACKAGES),
                "qrcode==8.2",
                "colorama==0.4.6",
            ],
            check=True,
        )
        importlib.invalidate_caches()
        importlib.import_module("qrcode")


def launch():
    ensure_dependencies()
    name = sys.argv[1] if len(sys.argv) > 1 else "main.py"
    target = (ROOT / name).resolve()
    if not target.is_relative_to(ROOT) or not target.is_file():
        raise RuntimeError("Select an existing program in this project.")
    import runpy

    sys.argv = [str(target)] + sys.argv[2:]
    runpy.run_path(str(target), run_name="__main__")


if __name__ == "__main__":
    try:
        launch()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print("Setup failed:", error)
        raise SystemExit(1)
