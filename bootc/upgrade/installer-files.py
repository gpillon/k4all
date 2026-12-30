#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The files of the k4all installer, which a release publishes for boot servers.

    installer-files.py take ISO --release V --arch x86_64|aarch64 --out DIR
    installer-files.py list DIR --release V --image IMAGE --index-digest SHA256 -o OUT

take  Copies the files out of an ISO of the release, as they are, to
      DIR/k4all-installer-V-ARCH-FILE. Needs xorriso.
list  Writes the list that a boot server reads first, as JSON:
      {"schema": 1, "release", "image", "indexDigest",
       "files": [{"name", "architecture", "path", "size", "sha256"}]}
      name    the asset of the release
      path    where the installer looks for it, below the address in inst.stage2
      IMAGE and SHA256 are the OS image of the release and its multi-arch index.

Both fail when a file of FILES is missing or empty, `list` for each architecture.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

ARCHES = ("aarch64", "x86_64")
FILES = ("images/install.img", "images/k4all_updates.img", "images/product.img",
         "images/pxeboot/initrd.img", "images/pxeboot/vmlinuz")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def name_of(path, release, arch):
    return "k4all-installer-%s-%s-%s" % (release, arch, os.path.basename(path))


def size_of(file, path):
    """The size of ``file``. ValueError when it is missing or empty."""
    size = os.path.getsize(file) if os.path.isfile(file) else 0
    if not size:
        raise ValueError("%s is missing or empty (%s of the ISO)" % (file, path))
    return size


def take(iso, release, arch, out):
    os.makedirs(out, exist_ok=True)
    files = {path: os.path.join(out, name_of(path, release, arch)) for path in FILES}
    command = ["xorriso", "-osirrox", "on", "-indev", iso]
    for path, file in files.items():
        command += ["-extract", "/" + path, file]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    for path, file in files.items():
        size = size_of(file, path)
        os.chmod(file, 0o644)       # an ISO has them read-only
        print("%11d  %s" % (size, os.path.basename(file)))
    if done.returncode:
        raise ValueError("xorriso cannot read %s:\n%s" % (iso, done.stderr))


def list_files(directory, release, image, digest):
    if not DIGEST.fullmatch(digest):
        raise ValueError("not the digest of an image: %r" % digest)
    files = []
    for arch in ARCHES:
        for path in FILES:
            name = name_of(path, release, arch)
            file = os.path.join(directory, name)
            size = size_of(file, path)
            with open(file, "rb") as fh:
                sha256 = hashlib.file_digest(fh, "sha256").hexdigest()
            files.append({"name": name, "architecture": arch, "path": path,
                          "size": size, "sha256": sha256})
    return {"schema": 1, "release": release, "image": image, "indexDigest": digest,
            "files": files}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("take", help="copy the files out of an ISO")
    p.add_argument("iso")
    p.add_argument("--arch", required=True, choices=ARCHES)
    p.add_argument("--out", required=True, metavar="DIR")
    p.add_argument("--release", required=True)
    p = sub.add_parser("list", help="write the list of the files")
    p.add_argument("directory")
    p.add_argument("--image", required=True)
    p.add_argument("--index-digest", required=True)
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--release", required=True)
    args = parser.parse_args()
    try:
        if args.command == "take":
            take(args.iso, args.release, args.arch, args.out)
            return 0
        found = list_files(args.directory, args.release, args.image, args.index_digest)
    except ValueError as exc:
        print("%serror: %s" % ("::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else "",
                               exc), file=sys.stderr)
        return 1
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(found, fh, indent=2)
        fh.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
