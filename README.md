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

## Building

Requires Blood 0.0.22 or later. The build is also exposed as a
[Thorn](https://github.com/anomalyco/thorn) recipe; the regex engine is
vendored under `vendor/regex` so the build step needs no network access.

The compact release build uses `--opt s` and `--strip-blame`:

```sh
scripts/build-release.sh blood-just
```

Or manually (pass `--db DIR` to keep the Blood store outside the tree):

```sh
blood --db "$HOME/.cache/blood-just/store-main" check --all-errors
blood --db "$HOME/.cache/blood-just/store-main" build --opt s --strip-blame -o blood-just
```

`--strip-blame` removes embedded source-location/blame metadata. It keeps
normal behavior and error messages intact, while panic diagnostics omit
function/file:line blame data. For a diagnostic build, omit `--strip-blame`.
The build requires only the system dynamic loader and libc (no embedded
runtime or custom FFI).

### Reproducible build with Thorn

On Linux x86-64, `thorn.js` pins Blood 0.0.22 and a minimal Clang/LLD seed
with verified archive hashes; `thorn.lock` records every recipe and source.
`thorn.js` defines local tool recipes so the Blood compiler binary is not
RPATH-patched (which would break its std-store hash) and avoids building
`cxxruntime`, `xz`, and `ncurses` just to link Clang.

```sh
thorn lock          # only needed after editing thorn.js
out=$(thorn build)
cp "$out/bin/blood-just" ./blood-just
./blood-just --version
```

Thorn runs the build offline in a sandbox; `source: "."` snapshots the whole
recipe directory except `.git`, so keep `.blood/` outside the repository.

### Binary size

Measured on Linux x86-64 with Blood 0.0.22:

| Binary | Size |
|---|---:|
| `blood-just` release (`--opt s --strip-blame`) | 2.36 MB |
| `blood-just` (`--opt 3 --strip-blame`) | 2.94 MB |
| `blood-just` initial unstripped-blame release | 3.67 MB |
| upstream `just` 1.60 release (stripped) | 6.23 MB |
| upstream `just` 1.60 release | 6.88 MB |

The compact binary is about **62% smaller** than a stripped upstream
release (66% smaller than the unstripped release). The embedded upstream
changelog and man page are stored compressed with a tiny LZSS/base64
decoder; `--changelog` and `--man` still reproduce the exact upstream
text. Completions, man page, and changelog are all included in the single
binary.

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
| `--version` | 0.53 ms | 0.88 ms |
| `--list` small justfile | 1.28 ms | 1.51 ms |
| `--evaluate` small | 1.27 ms | 1.36 ms |
| `--list` 300 recipes | 4.2 ms | 4.2 ms |
| `--variables` 300 recipes | 3.8 ms | 3.3 ms |
| `--dump` 300 recipes | 4.9 ms | 4.1 ms |
| `--dump --dump-format json` 300 recipes | 5.3 ms | 3.6 ms |
| `--list` 200 recipes + 200 aliases | 2.7 ms | 2.4 ms |
| `--list` 400-recipe dependency chain | 4.9 ms | 3.2 ms |
| `--fmt --check` 6400 lines | 2.9 ms | 5.5 ms |

The implementation is near startup/execution parity with upstream and
scales linearly on large justfiles. Run `scripts/benchmark.py --blood
./blood-just --just /path/to/upstream/just` to reproduce the core table on
your machine.

## Conformance Testing

Point the patched upstream harness at the built binary:

```sh
cd /tmp/opencode/just
JUST_BIN=/tmp/opencode/blood-just cargo test --test integration
```

The upstream integration tests live in `tests/` of the `just` checkout;
`JUST_BIN` selects the binary under test.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).

This is a clean-room-style pure-Blood reimplementation of the behavior of
[casey/just](https://github.com/casey/just). Upstream `just` and its
embedded changelog/completion scripts/man page are distributed under
CC0-1.0; the original project is by Casey Rodarmor and contributors.
