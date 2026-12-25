#!/bin/sh
# Run a deterministic workload through an instrumented just binary to collect PGO data.
# Usage: scripts/profile-workload.sh BINARY [REPS]
set -eu
if [ "$#" -lt 1 ]; then
    echo "Usage: scripts/profile-workload.sh BINARY [REPS]" >&2
    exit 2
fi
binary="$1"
reps="${2:-15}"
case "$binary" in
    /*) ;;
    *) binary="$(pwd)/$binary" ;;
esac

root="${TMPDIR:-/tmp}/blood-just-profile.$$"
trap 'rm -rf "$root"' EXIT HUP INT TERM
mkdir -p "$root/small" "$root/large"

cat > "$root/small/justfile" <<'EOF'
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
} > "$root/large/justfile"

run_small() { (cd "$root/small" && "$binary" "$@" >/dev/null 2>&1); }
run_large() { (cd "$root/large" && "$binary" "$@" >/dev/null 2>&1); }

i=0
while [ "$i" -lt "$reps" ]; do
    run_small --version
    run_small --list
    run_small --evaluate y
    run_small --dry-run build
    run_large --list
    run_large --dump
    run_large --dump --dump-format json
    run_large r0 a b
    i=$((i + 1))
done
