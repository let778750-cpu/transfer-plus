"""Install and verify the release-tested Windows BabelDOC extension."""
import base64
import csv
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PATCHED = "ab207127c14fd9dbab265facc7ae2ee7c48345df40fe3f5c7d8a469f68001c5f"
UPSTREAM = "1fdb6a254f7881ada4cca83d206f0e82f71526a24f22a449285237ca58ca7c1b"
NATIVE_PATH = Path("babeldoc/_rust_il.pyd")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(packages):
    if digest(packages / NATIVE_PATH) != PATCHED:
        raise ValueError("The runtime requires the tested BabelDOC section planner")


def update_record(packages):
    record, = packages.glob("babeldoc-0.7.1.dist-info/RECORD")
    with record.open(encoding="utf8", newline="") as stream:
        rows = list(csv.reader(stream))
    match, = (row for row in rows if row and row[0] == NATIVE_PATH.as_posix())
    checksum = base64.urlsafe_b64encode(bytes.fromhex(PATCHED)).decode().rstrip("=")
    expected = ["sha256=" + checksum, str((packages / NATIVE_PATH).stat().st_size)]
    if match[1:] == expected:
        return
    match[1:] = expected
    with tempfile.NamedTemporaryFile(dir=record.parent, delete=False, mode="w",
                                     encoding="utf8", newline="") as stream:
        temporary = Path(stream.name)
        try:
            csv.writer(stream, lineterminator="\n").writerows(rows)
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, record)
    finally:
        temporary.unlink(missing_ok=True)


def install(packages):
    library = packages / NATIVE_PATH
    current = digest(library)
    if current == PATCHED:
        update_record(packages)
        return
    if current != UPSTREAM:
        raise ValueError("Unexpected upstream BabelDOC native extension")
    archive = ROOT / "engine-patches/windows/section-engine.pyd.gz"
    with tempfile.NamedTemporaryFile(dir=library.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with gzip.open(archive, "rb") as source, temporary.open("wb") as target:
            shutil.copyfileobj(source, target)
        if digest(temporary) != PATCHED:
            raise ValueError("BabelDOC section planner checksum mismatch")
        os.replace(temporary, library)
        update_record(packages)
    finally:
        temporary.unlink(missing_ok=True)
