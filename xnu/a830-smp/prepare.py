#!/usr/bin/env python3
"""Reproduce the pinned public A830 subset without publishing a source or SDK archive."""
import hashlib
import json
from pathlib import Path
import shutil
import tarfile
import urllib.request

here = Path(__file__).resolve().parent
lock = json.loads((here / "public-inputs.json").read_text())
repo = lock["source_repository"]
archive = here.parent / "deps/a830.tar.gz"
request = urllib.request.Request(repo["url"], headers={"User-Agent": "Maple-A830-SMP"})
with urllib.request.urlopen(request) as data, archive.open("wb") as output:
    shutil.copyfileobj(data, output)
with archive.open("rb") as data:
    digest = hashlib.sha256()
    for chunk in iter(lambda: data.read(1024 * 1024), b""):
        digest.update(chunk)
    assert digest.hexdigest() == repo["sha256"]
with tarfile.open(archive) as upstream:
    for name in lock["source_files"]:
        dest = here.parent / "deps/a830" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        content = upstream.extractfile("hackios-xnu-kernel-" + repo["commit"] + "/" + name).read()
        assert hashlib.sha256(content).hexdigest() == lock["source_files"][name], name
        dest.write_bytes(content)
