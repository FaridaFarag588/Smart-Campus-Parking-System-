# The program stores documents for permits and photos for citations. Validation checks that a
# file exists and looks like an allowed format before the storage function copies it under a
# unique name.

"""Validate and store permit documents and violation evidence."""

import shutil
from pathlib import Path
from uuid import uuid4
from .values import require, text


# Check size and file signature before keeping the upload.
# Open the supplied file and inspect its size and initial bytes. A filename ending in
# .pdf or .png alone is insufficient evidence of its format.
def validate_file(reference, image=False):
    path = Path(text(str(reference), "File"))
    require(path.is_file(), "File does not exist.")
    extensions = (".png", ".jpg", ".jpeg") if image else (".pdf", ".png", ".jpg", ".jpeg")
    require(path.suffix.lower() in extensions,
            "Select a PNG or JPEG photo." if image else "Select a PDF, PNG or JPEG.")
    require(path.stat().st_size <= 5 * 1024 * 1024, "File must be at most 5 MB.")
    with path.open("rb") as stream:
        header = stream.read(16)
    valid = header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"))
    if not image:
        valid = valid or header.startswith(b"%PDF-")
    require(
        valid,
        "Select a PDF, PNG or JPEG." if not image else "Select a PNG or JPEG photo.",
    )
    return str(path.resolve())


# Keep the validated source path when storage is disabled. With a configured upload
# folder, copy the file under a unique name so earlier evidence is preserved.
def store_upload(reference, directory, image=False):
    source = Path(validate_file(reference, image=image))
    if not directory:
        return str(source)
    destination = Path(directory) / (
        str(uuid4()) + source.suffix.lower()
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return str(destination.resolve())
