#!/bin/sh
# Build the compact, optimized release binary.
#   Usage: scripts/build-release.sh [OUTPUT]
#
# Preferred path: full LTO + PGO + lld with ICF and the cold-code machine
# outliner, then strip remaining notes.  Requires clang, an ELF ld.lld and a
# matching llvm-profdata; if any is unavailable the script falls back to a
# plain `blood build --strip-blame --opt z` (no LTO/PGO) and says why.
# --strip-blame removes embedded source-location/blame metadata (~0.48 MB).
# Omit it for a diagnostic build with full panic locations.
# BLOOD_JUST_DB keeps the Blood build store outside the tree (default:
# ${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main) so Thorn snapshots
# stay small.
set -eu
cd "$(dirname "$0")/.."
root=$(pwd)
output="${1:-blood-just}"
BLOOD_BIN="${BLOOD:-$HOME/.blood/bin/blood}"
db="${BLOOD_JUST_DB:-${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main}"

find_clang() {
    for c in "${BLOOD_RELEASE_CLANG:-}" "${CLANG:-}"; do
        [ -n "$c" ] || continue
        [ -x "$c" ] || continue
        if "$c" --version 2>/dev/null | grep -q clang; then printf '%s\n' "$c"; return 0; fi
    done
    c=$(command -v clang 2>/dev/null || true)
    if [ -n "$c" ]; then
        real=$(readlink -f "$c" 2>/dev/null || printf '%s' "$c")
        case "$(basename "$real")" in
            clang|clang-[0-9]*)
                if [ -x "$real" ] && "$real" --version 2>/dev/null | grep -q clang; then
                    printf '%s\n' "$real"; return 0
                fi ;;
        esac
    fi
    for c in "$HOME"/.local/share/mise/installs/clang/*/bin/clang-* \
             "$HOME"/.local/share/mise/installs/clang/*/bin/clang \
             "$HOME"/bin/clang /usr/bin/clang /usr/bin/clang-*; do
        [ -x "$c" ] || continue
        case "$(basename "$c")" in clang++*) continue ;; esac
        if "$c" --version 2>/dev/null | grep -q clang; then
            printf '%s\n' "$c"; return 0
        fi
    done
    return 1
}

find_sysroot() {
    if [ -n "${BLOOD_RELEASE_SYSROOT:-}" ]; then
        [ -d "$BLOOD_RELEASE_SYSROOT" ] && printf '%s\n' "$BLOOD_RELEASE_SYSROOT" && return 0
    fi
    res=$("$CLANG" -print-resource-dir 2>/dev/null || true)
    prefix=""
    if [ -n "$res" ]; then
        prefix=$(dirname "$(dirname "$(dirname "$res")")" 2>/dev/null || true)
    fi
    for cand in "${prefix:+$prefix/x86_64-conda-linux-gnu/sysroot}" \
                "${prefix:+$prefix/sysroot}" \
                "$(dirname "$(dirname "$CLANG")")/x86_64-conda-linux-gnu/sysroot"; do
        [ -n "$cand" ] && [ -d "$cand" ] && printf '%s\n' "$cand" && return 0
    done
    return 1
}

find_lld() {
    for p in "${BLOOD_RELEASE_LLD:-}" "${BLOOD_LLVM_BIN:+$BLOOD_LLVM_BIN/ld.lld}"; do
        [ -n "$p" ] || continue
        if [ -x "$p" ] && "$p" --version >/dev/null 2>&1; then printf '%s\n' "$p"; return 0; fi
    done
    for p in \
        "$HOME/.rustup/toolchains/stable-x86_64-unknown-linux-gnu/lib/rustlib/x86_64-unknown-linux-gnu/bin/gcc-ld/ld.lld" \
        "$HOME"/.rustup/toolchains/*/lib/rustlib/x86_64-unknown-linux-gnu/bin/gcc-ld/ld.lld; do
        [ -x "$p" ] || continue
        if "$p" --version >/dev/null 2>&1; then printf '%s\n' "$p"; return 0; fi
    done
    p=$(command -v ld.lld 2>/dev/null || true)
    if [ -n "$p" ] && "$p" --version >/dev/null 2>&1; then printf '%s\n' "$p"; return 0; fi
    return 1
}

find_profdata() {
    clang_major=$("$CLANG" --version 2>/dev/null | sed -n 's/.*clang version \([0-9][0-9]*\).*/\1/p' | head -1)
    fallback=""
    for p in "${BLOOD_RELEASE_PROFDATA:-}" \
             "$(command -v llvm-profdata 2>/dev/null || true)" \
             "$HOME"/.rustup/toolchains/*/lib/rustlib/x86_64-unknown-linux-gnu/bin/llvm-profdata \
             "$(dirname "$CLANG")"/llvm-profdata; do
        [ -n "$p" ] || continue
        [ -x "$p" ] || continue
        ver=$("$p" --version 2>/dev/null | sed -n 's/.*LLVM version \([0-9][0-9]*\).*/\1/p' | head -1)
        if [ -n "$clang_major" ] && [ "$ver" = "$clang_major" ]; then
            printf '%s\n' "$p"; return 0
        fi
        [ -n "$fallback" ] || fallback="$p"
    done
    if [ -n "$fallback" ]; then printf '%s\n' "$fallback"; return 0; fi
    return 1
}

fallback() {
    echo "build-release: $*; falling back to plain optimized build" >&2
    unset BLOOD_CC BLOOD_WRAP_CLANG BLOOD_WRAP_LLD BLOOD_WRAP_SYSROOT BLOOD_WRAP_NOPIE BLOOD_WRAP_OUTLINER BLOOD_WRAP_GLOBAL_MERGE
    "$BLOOD_BIN" --db "$db" build --strip-blame --opt z -o "$output"
    exit 0
}

CLANG=$(find_clang || true)
if [ -z "$CLANG" ]; then fallback "no clang driver found"; fi
SYSROOT=$(find_sysroot || true)
if [ -z "$SYSROOT" ]; then fallback "no clang sysroot found"; fi
LLD=$(find_lld || true)
if [ -z "$LLD" ]; then fallback "no usable ld.lld found (GNU ld cannot read LTO bitcode)"; fi
PROFDATA=$(find_profdata || true)
if [ -z "$PROFDATA" ]; then fallback "no llvm-profdata found"; fi

"$BLOOD_BIN" --db "$db" check --all-errors

tmp=$(mktemp -d "${TMPDIR:-/tmp}/blood-just-release.XXXXXX")
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
mkdir -p "$tmp/bin" "$tmp/prof"

cat > "$tmp/bin/ld.lld" <<EOF
#!/bin/sh
exec "$LLD" --sysroot="$SYSROOT" --icf=all "\$@"
EOF
chmod +x "$tmp/bin/ld.lld"

cat > "$tmp/bin/clang-wrap" <<'EOF'
#!/bin/sh
set -eu
clang="${BLOOD_WRAP_CLANG:?}"
lld="${BLOOD_WRAP_LLD:?}"
sysroot="${BLOOD_WRAP_SYSROOT:?}"
for a in "$@"; do
    case "$a" in -c|-E|-S|--version|-cc1|-cc1as|-print-*) exec "$clang" "$@" ;; esac
done
[ "${BLOOD_WRAP_NOPIE:-}" = "1" ] && set -- "$@" -no-pie
set -- "$@" "-fuse-ld=$lld" "-Wl,--sysroot=$sysroot" "-Wl,--icf=all" \
    "-Wl,-mllvm,-inline-threshold=0" "-Wl,-mllvm,-enable-merge-functions" \
    "-Wl,--no-rosegment" "-Wl,-z,noseparate-code" "-Wl,--no-eh-frame-hdr"
[ "${BLOOD_WRAP_GLOBAL_MERGE:-1}" = "1" ] && set -- "$@" "-Wl,-mllvm,-enable-global-merge-func"
[ "${BLOOD_WRAP_OUTLINER:-}" = "optimistic-pgo" ] && set -- "$@" "-Wl,-mllvm,-enable-machine-outliner=optimistic-pgo"
exec "$clang" "$@"
EOF
chmod +x "$tmp/bin/clang-wrap"

lld_major=$("$LLD" --version 2>/dev/null | sed -n 's/.*LLD \([0-9][0-9]*\).*/\1/p' | head -1)
if [ -n "$lld_major" ] && [ "$lld_major" -ge 22 ]; then
    export BLOOD_WRAP_GLOBAL_MERGE=1
    outliner=optimistic-pgo
else
    export BLOOD_WRAP_GLOBAL_MERGE=0
    outliner=
fi
export BLOOD_WRAP_CLANG="$CLANG"
export BLOOD_WRAP_LLD="$LLD"
export BLOOD_WRAP_SYSROOT="$SYSROOT"
export BLOOD_CC="$tmp/bin/clang-wrap"

# 1. Instrumented LTO build.
if ! PATH="$tmp/bin:$PATH" BLOOD_WRAP_NOPIE=1 BLOOD_WRAP_OUTLINER= \
    "$BLOOD_BIN" --db "$tmp/db-gen" build --strip-blame --opt z \
    --lto=full --pgo=generate="$tmp/prof" -o "$tmp/instrumented" >"$tmp/gen.log" 2>&1; then
    cat "$tmp/gen.log" >&2
    rm -rf "$tmp/db-gen"
    fallback "instrumented build failed"
fi
rm -rf "$tmp/db-gen"

# 2. Collect and merge a representative profile.
mkdir -p "$tmp/w/small" "$tmp/w/large"
cat > "$tmp/w/small/justfile" <<'EOF'
# sample justfile
set shell := ['sh', '-cu']
x := 'hello'
y := x + ' world'

# greet someone
greet name='world':
  echo {{y}} {{name}}

build: greet
  echo built
EOF
{
    echo 'set shell := ["sh", "-cu"]'
    echo 'x := "hello"'
    echo
    i=0
    while [ "$i" -lt 300 ]; do
        echo "# recipe $i"
        echo "r$i a b=\"default\":"
        echo "  @echo {{a}} {{b}} $i"
        echo
        i=$((i + 1))
    done
} > "$tmp/w/large/justfile"
i=0
while [ "$i" -lt 15 ]; do
    (cd "$tmp/w/small" && "$tmp/instrumented" --version >/dev/null 2>&1)
    (cd "$tmp/w/small" && "$tmp/instrumented" --list >/dev/null 2>&1)
    (cd "$tmp/w/small" && "$tmp/instrumented" --evaluate y >/dev/null 2>&1)
    (cd "$tmp/w/small" && "$tmp/instrumented" --dry-run build >/dev/null 2>&1)
    (cd "$tmp/w/large" && "$tmp/instrumented" --list >/dev/null 2>&1)
    (cd "$tmp/w/large" && "$tmp/instrumented" --variables >/dev/null 2>&1)
    (cd "$tmp/w/large" && "$tmp/instrumented" --dump >/dev/null 2>&1)
    (cd "$tmp/w/large" && "$tmp/instrumented" --dump --dump-format json >/dev/null 2>&1)
    (cd "$tmp/w/large" && "$tmp/instrumented" --fmt --check >/dev/null 2>&1) || true
    (cd "$tmp/w/large" && "$tmp/instrumented" r0 a b >/dev/null 2>&1)
    i=$((i + 1))
done
if ! "$PROFDATA" merge -o "$tmp/pgo.profdata" "$tmp/prof"/*.profraw; then
    fallback "llvm-profdata merge failed (version mismatch?)"
fi
rm -rf "$tmp/instrumented" "$tmp/prof" "$tmp/w"

# 3. Final LTO + PGO build.
if ! PATH="$tmp/bin:$PATH" BLOOD_WRAP_NOPIE=1 BLOOD_WRAP_OUTLINER="$outliner" \
    "$BLOOD_BIN" --db "$tmp/db-use" build --strip-blame --opt z \
    --lto=full --pgo=use="$tmp/pgo.profdata" -o "$output"; then
    rm -rf "$tmp/db-use"
    fallback "final LTO/PGO build failed"
fi
rm -rf "$tmp/db-use"

# 4. Drop toolchain-only notes left outside the loaded segments.
if command -v strip >/dev/null 2>&1; then
    strip --strip-all -R .comment -R .annobin.notes -R .gnu.build.attributes "$output" 2>/dev/null || true
fi
