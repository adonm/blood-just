#!/bin/sh
# Build the compact, optimized release binary.
#   Usage: scripts/build-release.sh [OUTPUT]
# --strip-blame removes embedded source-location/blame metadata (~0.48 MB).
# Omit it for a diagnostic build with full panic locations.
set -eu
cd "$(dirname "$0")/.."
output="${1:-blood-just}"
"$HOME/.blood/bin/blood" check --all-errors
"$HOME/.blood/bin/blood" build --strip-blame --opt s -o "$output"
