#!/bin/sh
# Clang driver wrapper used by build-release.sh.
# Compile invocations pass through unchanged; link invocations add lld/sysroot,
# size-oriented LTO options, ICF and (for PGO builds) the optimistic-PGO outliner.
set -eu
clang="${BLOOD_WRAP_CLANG:?}"
lld="${BLOOD_WRAP_LLD:?}"
sysroot="${BLOOD_WRAP_SYSROOT:?}"

for a in "$@"; do
    case "$a" in
        -c|-E|-S|--version|-cc1|-cc1as|-print-*)
            exec "$clang" "$@"
            ;;
    esac
done

if [ "${BLOOD_WRAP_NOPIE:-}" = "1" ]; then
    set -- "$@" -no-pie
fi
set -- "$@" \
    "-fuse-ld=$lld" \
    "-Wl,--sysroot=$sysroot" \
    "-Wl,--icf=all" \
    "-Wl,-mllvm,-inline-threshold=0" \
    "-Wl,-mllvm,-enable-merge-functions" \
    "-Wl,--no-rosegment" \
    "-Wl,-z,noseparate-code" \
    "-Wl,--no-eh-frame-hdr"
if [ "${BLOOD_WRAP_GLOBAL_MERGE:-1}" = "1" ]; then
    set -- "$@" "-Wl,-mllvm,-enable-global-merge-func"
fi
if [ "${BLOOD_WRAP_OUTLINER:-}" = "optimistic-pgo" ]; then
    set -- "$@" "-Wl,-mllvm,-enable-machine-outliner=optimistic-pgo"
fi
exec "$clang" "$@"
