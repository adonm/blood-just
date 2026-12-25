# blood-just

A pure-[Blood](https://github.com/anomalyco/blood) implementation of
[`just`](https://github.com/casey/just) 1.60.0: a command runner with
justfile recipes, dependencies, expressions, modules, dotenv support,
formatting, JSON dumping, completion, and recipe caching.

This repository contains zero `unsafe` code and zero custom FFI.

## Status

The implementation targets behavioral parity with upstream `just`
1.60.0 and is exercised against upstream's integration test suite.

- Upstream integration suite: **1960 passed, 1 failed, 18 ignored**.
- The single failure is a harness assumption:
  `functions::test_just_executable_function` compares
  `just_executable()` against the harness's compiled `CARGO_BIN_EXE_just`
  path rather than the `JUST_BIN` under test. `just_executable()` correctly
  reports the running `blood-just` executable.
- The 18 ignored tests are upstream-ignored tests.
- Deterministic differential harness: **all 183 targeted cases (749
  invocations)** and all 1,300 generated justfiles across seeds 1–4 match
  upstream `just` 1.60 byte-for-byte on stdout, stderr, and exit status.

## Repository layout

| Path | Purpose |
|---|---|
| `src/` | Pure-Blood implementation of the `just` CLI, parser, analyzer, evaluator, runner, formatter, JSON and completion support |
| `vendor/regex/` | Vendored pure-Blood regex engine used by the `regex` dependency |
| `scripts/build-release.sh` | Reproducible full-LTO/PGO/linker-optimized release build with plain-build fallback |
| `thorn.js`, `thorn.lock` | Reproducible Thorn build recipe and pinned toolchain/source lock |
| `scripts/benchmark.py` | Interleaved benchmark harness against an upstream `just` binary |
| `scripts/differential_test.py` | Deterministic differential/fuzz harness against upstream `just` |
| `scripts/differential_test_findings.md` | Baseline mismatch catalog and current harness status |

## Building

Requires Blood 0.0.22 or later. The build is also exposed as a
[Thorn](https://github.com/anomalyco/thorn) recipe; the regex engine is
vendored under `vendor/regex` so the build step needs no network access.

The release build is driven by `scripts/build-release.sh`:

```sh
scripts/build-release.sh blood-just
```

It performs an instrumented full-LTO build, runs a deterministic profiling
workload, and then links the final `--opt z --strip-blame` binary with PGO,
LLD ICF, function merging, non-PIE layout, and the optimistic-PGO machine
outliner, followed by section-note stripping. It requires Clang, an ELF
`ld.lld`, and a matching `llvm-profdata`; if any is missing it falls back to
plain `blood build --strip-blame --opt z` and explains why.

The build passes `--db` to keep the Blood store outside the tree (default:
`${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main`; override with
`BLOOD_JUST_DB`). For a plain manual fallback:

```sh
blood --db "$HOME/.cache/blood-just/store-main" check --all-errors
blood --db "$HOME/.cache/blood-just/store-main" build --opt z --strip-blame -o blood-just
```

`--strip-blame` removes embedded source-location/blame metadata. It keeps
normal behavior and error messages intact, while panic diagnostics omit
function/file:line blame data. The build requires only the system dynamic
loader and libc (no embedded runtime or custom FFI).

### Reproducible build with Thorn

On Linux x86-64, `thorn.js` pins Blood 0.0.22 and a minimal Clang 19/LLD
seed with verified archive hashes; `thorn.lock` records every recipe and
source. `thorn.js` defines local tool recipes so the Blood compiler binary is
not RPATH-patched (which would break its std-store hash) and avoids building
`cxxruntime`, `xz`, and `ncurses` just to link Clang. The pinned tool set also
supplies `llvm-profdata` and the profile runtime, so the same full-LTO/PGO
release script runs in the sandbox.

```sh
thorn lock          # only needed after editing thorn.js
out=$(thorn build)
cp "$out/bin/blood-just" ./blood-just
./blood-just --version
```

Thorn runs the build offline in a sandbox; `source: "."` snapshots the whole
recipe directory except `.git`, so keep `.blood/` outside the repository.
LLD 19 lacks the newest LLVM codegen flags, so the Thorn build skips those
flags while still applying full LTO and PGO.

### Binary size

Measured on Linux x86-64 with Blood 0.0.22:

| Binary | Size | Exact bytes |
|---|---:|---:|
| `blood-just` release (full LTO + PGO + LLD, stripped) | 2.02 MB | 2,019,576 |
| `blood-just` reproducible Thorn build (pinned Clang 19 + LTO/PGO) | 2.24 MB | 2,242,168 |
| upstream `just` 1.60 release (stripped) | 6.23 MB | 6,233,184 |
| upstream `just` 1.60 release | 6.88 MB | 6,882,592 |

The host release binary is about **68% smaller** than a stripped upstream
release (71% smaller than the unstripped release). The release build is
byte-reproducible on the same host/toolchain; the current host build SHA-256
is `31acdf1aa9819c2263c8160b9d00374132289c2fb8499f46734a5115d0ea06dc`.
The embedded upstream changelog, man page, help text, and dynamic-completion
flag tables are stored as raw DEFLATE byte arrays with a compact RFC 1951
decoder; `--changelog` and `--man` still reproduce the exact upstream text.
Completions, man page, and changelog are all included in the single binary.

## Usage

```sh
./blood-just --version
./blood-just --list
./blood-just recipe arg
./blood-just --evaluate
./blood-just --dump
./blood-just --dump --dump-format json
./blood-just --fmt
./blood-just --choose
./blood-just --clean
./blood-just --completions bash
./blood-just --man
./blood-just --changelog
```

`JUST_COMPLETE=bash|zsh|fish|elvish|powershell` enables dynamic
completion.

## Performance

Measured against upstream `just` 1.60 on the same host (warm cache,
median subprocess wall time; 300-recipe justfile for large workloads):

| Workload | `blood-just` | upstream `just` |
|---|---:|---:|
| `--version` | 0.50 ms | 0.85 ms |
| `--list` small justfile | 1.14 ms | 1.50 ms |
| `--evaluate` small | 1.18 ms | 1.39 ms |
| `--dry-run` small | 1.29 ms | 1.35 ms |
| `--list` 300 recipes | 2.00 ms | 4.14 ms |
| `--variables` 300 recipes | 2.03 ms | 3.26 ms |
| `--dump` 300 recipes | 2.40 ms | 4.10 ms |
| `--dump --dump-format json` 300 recipes | 1.94 ms | 3.63 ms |
| `--list` 200 recipes + 200 aliases | 1.57 ms | 2.48 ms |
| `--list` 400-recipe dependency chain | 1.77 ms | 3.27 ms |
| `--fmt --check` 6400 lines | 2.48 ms | 6.02 ms |

The implementation beats upstream across all measured workloads and scales
linearly on large justfiles. Run `scripts/benchmark.py --blood ./blood-just
--just /path/to/upstream/just` to reproduce the table on your machine.

## Conformance Testing

The implementation is checked with both upstream's integration suite and a
standalone deterministic differential harness.

Point the upstream harness at the built binary (the test checkout's harness
must read `JUST_BIN`):

```sh
cd /path/to/just
JUST_BIN=/path/to/blood-just cargo test --test integration -- --test-threads=16
```

The upstream integration tests live in `tests/` of the `just` checkout;
`JUST_BIN` selects the binary under test. The expected baseline is **1960
passed, 1 failed, 18 ignored**; the single failure is the
`functions::test_just_executable_function` path assumption described above.

For deterministic behavioral comparison without the Rust harness, run the
differential suite against an upstream release binary:

```sh
python3 scripts/differential_test.py --blood ./blood-just --just just
```

`--cases 0` runs the 183 targeted cases; non-zero values append seeded
generated justfiles (`--cases 300 --seed 1` is the standard randomized smoke
run). Use `--list-cases` to inspect case names and `--filter` to narrow a run.
See `scripts/differential_test_findings.md` for the corpus and the historical
mismatch catalog.

## Development checks

Run these before committing changes:

```sh
blood --db "$HOME/.cache/blood-just/store-main" check --all-errors
scripts/build-release.sh /tmp/blood-just
scripts/benchmark.py --blood /tmp/blood-just --just /path/to/just
python3 scripts/differential_test.py --blood /tmp/blood-just --just /path/to/just \
  --cases 0
```

To exercise the reproducible Thorn build as well:

```sh
out=$(thorn build)
"$out/bin/blood-just" --version
```

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).

This is a clean-room-style pure-Blood reimplementation of the behavior of
[casey/just](https://github.com/casey/just). Upstream `just` and its
embedded changelog/completion scripts/man page are distributed under
CC0-1.0; the original project is by Casey Rodarmor and contributors.
