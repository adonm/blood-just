blood := env("BLOOD", env("HOME") / ".blood/bin/blood")
db := env("BLOOD_JUST_DB", env("XDG_CACHE_HOME", env("HOME") / ".cache") / "blood-just/store-main")
default_prefix := env("PREFIX", env("HOME") / ".local")

# List available recipes
default:
    @{{ just_executable() }} --list

# Type-check all sources and tests
check:
    {{ blood }} --db "{{ db }}" check --all-errors

# Lint Blood sources
lint:
    {{ blood }} --db "{{ db }}" lint src/

# Run full standalone Blood test suite in-process
test *args:
    {{ blood }} --db "{{ db }}" test src/tests/ {{ args }}

# Build the optimized release binary (full LTO + PGO + LLD)
build out="blood-just":
    BLOOD="{{ blood }}" BLOOD_JUST_DB="{{ db }}" scripts/build-release.sh "{{ out }}"

# Run full Blood test suite against a compiled binary (including live parallel & OS signal tests)
test-bin bin="/tmp/opencode/blood-just-test" *args:
    @if [ ! -x "{{ bin }}" ]; then {{ just_executable() }} build "{{ bin }}"; fi
    BLOOD_NO_VERDICT_CACHE=1 JUST_BIN="{{ bin }}" {{ blood }} --db "{{ db }}" test src/tests/ {{ args }}

# Run live differential tests and fuzzer against upstream just
diff upstream="just" bin="/tmp/opencode/blood-just-test":
    @if [ ! -x "{{ bin }}" ]; then {{ just_executable() }} build "{{ bin }}"; fi
    BLOOD_NO_VERDICT_CACHE=1 JUST_BIN="{{ bin }}" UPSTREAM_JUST="{{ upstream }}" {{ blood }} --db "{{ db }}" test src/tests/diff/ src/tests/fuzz_tests.blood

# Run end-to-end subprocess benchmarks against upstream just
bench upstream="just" bin="/tmp/opencode/blood-just-test":
    @if [ ! -x "{{ bin }}" ]; then {{ just_executable() }} build "{{ bin }}"; fi
    {{ blood }} --db "{{ db }}" run --release scripts/bench.blood -- --blood "{{ bin }}" --just "{{ upstream }}"

# Run in-process microbenchmarks
microbench *args:
    {{ blood }} --db "{{ db }}" bench {{ args }}

# Build reproducible package with Thorn
thorn:
    thorn build

# Build and install drop-in `just` binary, `blood-just` symlink, man page, and shell completions
install prefix=default_prefix bin="":
    #!/usr/bin/env sh
    set -eu
    src="{{ bin }}"
    tmp=""
    if [ -z "$src" ]; then
        tmp="$(mktemp -d)"
        trap 'rm -rf "$tmp"' EXIT
        src="$tmp/just"
        BLOOD="{{ blood }}" BLOOD_JUST_DB="{{ db }}" scripts/build-release.sh "$src"
    fi
    mkdir -p "{{ prefix }}/bin" \
        "{{ prefix }}/share/man/man1" \
        "{{ prefix }}/share/bash-completion/completions" \
        "{{ prefix }}/share/zsh/site-functions" \
        "{{ prefix }}/share/fish/vendor_completions.d" \
        "{{ prefix }}/share/elvish/lib"
    install -m 755 "$src" "{{ prefix }}/bin/just"
    ln -sf just "{{ prefix }}/bin/blood-just"
    "{{ prefix }}/bin/just" --man > "{{ prefix }}/share/man/man1/just.1"
    "{{ prefix }}/bin/just" --completions bash > "{{ prefix }}/share/bash-completion/completions/just"
    "{{ prefix }}/bin/just" --completions zsh > "{{ prefix }}/share/zsh/site-functions/_just"
    "{{ prefix }}/bin/just" --completions fish > "{{ prefix }}/share/fish/vendor_completions.d/just.fish"
    "{{ prefix }}/bin/just" --completions elvish > "{{ prefix }}/share/elvish/lib/just.elv"
    printf 'installed %s (%s)\n' "{{ prefix }}/bin/just" "$("{{ prefix }}/bin/just" --version)"

# Remove installed `just`, `blood-just`, man page, and shell completions
uninstall prefix=default_prefix:
    rm -f "{{ prefix }}/bin/just" \
        "{{ prefix }}/bin/blood-just" \
        "{{ prefix }}/share/man/man1/just.1" \
        "{{ prefix }}/share/bash-completion/completions/just" \
        "{{ prefix }}/share/zsh/site-functions/_just" \
        "{{ prefix }}/share/fish/vendor_completions.d/just.fish" \
        "{{ prefix }}/share/elvish/lib/just.elv"

# Create a portable release archive containing `just`, man page, completions, and checksums
package target="linux-x86_64" version="1.60.0" bin="blood-just" out="dist":
    #!/usr/bin/env sh
    set -eu
    stage="$(mktemp -d)"
    trap 'rm -rf "$stage"' EXIT
    mkdir -p "{{ out }}" "$stage/completions"
    cp "{{ bin }}" "$stage/just"
    chmod 755 "$stage/just"
    cp LICENSE README.md "$stage/"
    "$stage/just" --man > "$stage/just.1"
    for sh in bash zsh fish elvish nushell powershell; do
        "$stage/just" --completions "$sh" > "$stage/completions/just.$sh"
    done
    archive="{{ out }}/blood-just-{{ version }}-{{ target }}.tar.gz"
    tar -C "$stage" -czf "$archive" .
    (cd "{{ out }}" && sha256sum "$(basename "$archive")" > "$(basename "$archive").sha256")
    printf 'packaged %s\n' "$archive"
