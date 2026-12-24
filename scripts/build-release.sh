#!/bin/sh
# Build the compact, optimized release binary.
#   Usage: scripts/build-release.sh [OUTPUT]
# --strip-blame removes embedded source-location/blame metadata (~0.48 MB).
# Omit it for a diagnostic build with full panic locations.
# BLOOD_JUST_DB keeps the Blood build store outside the tree (default:
# ${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main) so Thorn snapshots
# stay small.
set -eu
cd "$(dirname "$0")/.."
output="${1:-blood-just}"
blood="${BLOOD:-$HOME/.blood/bin/blood}"
db="${BLOOD_JUST_DB:-${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main}"
"$blood" --db "$db" check --all-errors
"$blood" --db "$db" build --strip-blame --opt s -o "$output"
