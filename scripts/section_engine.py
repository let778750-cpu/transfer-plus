"""Build the Windows planner from pinned source, or install a tested wheel."""
import base64
import csv
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PATCHED = "9771d2140639f8c01466a0e4f7d0ff2fe39140b26f129a6f4241ebbfba7d3d4d"
BENCHMARK_BUILD = "e1cf9a31c37f7586907332293677dc7b86bec56f4c92e27e05f3a666bd5fb294"
UPSTREAM = "1fdb6a254f7881ada4cca83d206f0e82f71526a24f22a449285237ca58ca7c1b"
NATIVE_PATH = Path("babeldoc/_rust_il.pyd")
REVISION = "d922e2b0c5a353bde8731921eb442c07ae75849d"
SOURCE_SHA256 = "bd945ffafad00a04009b4d1fd2fb23248c8c291a6c8895a8812be89a77d49eed"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify(packages, expected=PATCHED):
    if not re.fullmatch(r"[0-9a-f]{64}", expected) or digest(packages / NATIVE_PATH) != expected:
        raise ValueError("The runtime requires the tested BabelDOC section planner")


def update_record(packages, native_hash):
    record, = packages.glob("babeldoc-0.7.1.dist-info/RECORD")
    with record.open(encoding="utf8", newline="") as stream:
        rows = list(csv.reader(stream))
    match, = (row for row in rows if row and row[0] == NATIVE_PATH.as_posix())
    checksum = base64.urlsafe_b64encode(bytes.fromhex(native_hash)).decode().rstrip("=")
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


def build_wheel(work, python, source_zip=None):
    archive = source_zip
    if archive is None:
        archive = work / "upstream.zip"
        urllib.request.urlretrieve(f"https://codeload.github.com/funstory-ai/BabelDOC/zip/{REVISION}", archive)
    if digest(archive) != SOURCE_SHA256:
        raise ValueError("Unexpected BabelDOC source archive")
    with zipfile.ZipFile(archive) as upstream:
        upstream.extractall(work)
    source = work / f"BabelDOC-{REVISION}"
    # A user-supplied TEMP may be inside another Git worktree.
    subprocess.run(["git", "init", "--quiet"], cwd=source, check=True)
    subprocess.run(["git", "apply", str(ROOT / "engine-patches/section-batches.patch")], cwd=source, check=True)
    subprocess.run(["maturin", "build", "--locked", "--release", "-i", str(python), "--out", str(work)],
                   cwd=source, check=True)
    wheel, = work.glob("babeldoc-0.7.1-*-win_amd64.whl")
    return wheel


def install(packages, python, *, tested_wheel=None, source_zip=None):
    library = packages / NATIVE_PATH
    current = digest(library)
    if current in (PATCHED, BENCHMARK_BUILD):
        update_record(packages, current)
        return
    if current != UPSTREAM:
        raise ValueError("Unexpected upstream BabelDOC native extension")
    with tempfile.NamedTemporaryFile(dir=library.parent, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        with tempfile.TemporaryDirectory() as work:
            wheel = tested_wheel or build_wheel(Path(work), python, source_zip)
            with zipfile.ZipFile(wheel) as bundle, bundle.open(NATIVE_PATH.as_posix()) as source, temporary.open("wb") as target:
                shutil.copyfileobj(source, target)
        native_hash = digest(temporary)
        if tested_wheel and native_hash not in (PATCHED, BENCHMARK_BUILD):
            raise ValueError("Wheel does not contain the release-tested BabelDOC section planner")
        os.replace(temporary, library)
        update_record(packages, native_hash)
    finally:
        temporary.unlink(missing_ok=True)
