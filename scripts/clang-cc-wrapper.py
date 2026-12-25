#!/usr/bin/env python3
"""Clang driver wrapper used by build-release.sh.

Compile invocations pass through unchanged; link invocations add the lld/sysroot,
size-oriented LTO options, ICF and (for the final PGO build) the PGO outliner.
"""
import os
import sys

clang = os.environ["BLOOD_WRAP_CLANG"]
args = sys.argv[1:]
compile_mode = any(
    a in ("-c", "-E", "-S", "--version", "-cc1", "-cc1as") or a.startswith("-print-")
    for a in args
)
if compile_mode:
    os.execv(clang, [clang] + args)

lld = os.environ["BLOOD_WRAP_LLD"]
sysroot = os.environ["BLOOD_WRAP_SYSROOT"]
extra = [
    "-fuse-ld=" + lld,
    "-Wl,--sysroot=" + sysroot,
    "-Wl,--icf=all",
    "-Wl,-mllvm,-inline-threshold=0",
    "-Wl,-mllvm,-enable-merge-functions",
    "-Wl,-mllvm,-enable-global-merge-func",
    "-Wl,--no-rosegment",
    "-Wl,-z,noseparate-code",
    "-Wl,--no-eh-frame-hdr",
]
if os.environ.get("BLOOD_WRAP_NOPIE") == "1":
    extra.insert(0, "-no-pie")
if os.environ.get("BLOOD_WRAP_OUTLINER") == "optimistic-pgo":
    extra.append("-Wl,-mllvm,-enable-machine-outliner=optimistic-pgo")
os.execv(clang, [clang] + args + extra)
