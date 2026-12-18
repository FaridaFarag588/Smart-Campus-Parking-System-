# Some tests run directly through Python's test discovery. This small setup step lets them find
# the copy of the QR library supplied inside the project folder.

"""Make bundled, licensed pure-Python libraries visible to test discovery."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".packages"))
