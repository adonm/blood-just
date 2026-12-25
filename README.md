# blood-just

A pure-[Blood](https://github.com/anomalyco/blood) implementation of
[`just`](https://github.com/casey/just) 1.60.0: a command runner with
justfile recipes, `[parallel]` dependencies and `--jobs`, POSIX signal
handling and `[continue]`, expressions, modules, dotenv support,
formatting, JSON dumping, completion, and recipe caching.

This repository contains zero `unsafe` code, zero custom FFI, and zero
Python or Rust test harnesses—all source, tests, fuzzers, and benchmarks
are written in Blood.

## Status

- Pure-Blood test suite (`blood test`): **329 test targets passing**
  (2,900+ invocations covering unit tests, 183 targeted differential cases /
  749 invocations, seeded randomized justfile fuzzers, 2,041 migrated
  upstream integration test invocations, all 36 multi-step cache tests,
  all 5 `[parallel]`/`--jobs` concurrency tests, and all 13 Linux POSIX
  signal/`[continue]`/forwarding tests). Runs standalone in-process by
  default, or against a compiled binary via `JUST_BIN`.
- Live differential mode: setting `UPSTREAM_JUST=/path/to/just` runs the
  differential suite and seeded fuzzer side-by-side against upstream `just`
  1.60 and asserts byte-for-byte parity on exit status, stdout, and stderr.
- Upstream integration suite (external checkout): **1960 passed, 1 failed,
  18 ignored** in ~0.62s (the single failure is `test_just_executable_function`
  comparing `just_executable()` against Cargo's `CARGO_BIN_EXE_just`), plus
  **17/17** non-hanging `--ignored` tests passing (`parallel::*` 5/5 and
  `signals::*` 12/12; `signals::forwarding` hangs identically on upstream
  `just` on Fedora where `/bin/sh` is `bash` and passes byte-for-byte in
  `signals_tests.blood` with `exec`).

## Repository layout

| Path | Purpose |
|---|---|
| `src/main.blood`, `types.blood`, `util.blood` | CLI entry point, AST/config types, path/FS/OS helpers |
| `src/cli/` | Option parsing, validation, static and dynamic shell completions |
| `src/parse/` | Lexer, parser, module/import/glob loader, attributes |
| `src/analyze/` | Settings evaluation, static validation, assignment DAG, `.env` parser |
| `src/eval/` | Expression evaluator, stdlib-backed builtins, Unicode string helpers, SemVer |
| `src/exec/` | Process execution, `[parallel]`/`--jobs` recipe runner, POSIX signal supervisor (`SignalBus`), recipe caching |
| `src/output/` | Listing, `--show`/`--usage`/`--evaluate`, formatter, Patience/Myers diff, JSON, Markdown, compressed `--changelog`/`--man` |
| `src/tests/` | Pure-Blood unit, differential (`diff/`), seeded fuzzer (`fuzz_tests.blood`), migrated upstream integration (`integration/`), and microbenchmark (`bench_tests.blood`) suites |
| `vendor/regex/` | Vendored pure-Blood regex engine |
| `scripts/bench.blood` | Pure-Blood subprocess benchmark comparing `blood-just` vs upstream `just` |
| `scripts/build-release.sh` | Self-contained full-LTO + PGO + LLD release build script (with plain fallback) |
| `justfile` | Dogfooded recipes for checking, testing, benchmarking, packaging, and drop-in install/uninstall |
| `thorn.js`, `thorn.lock` | Reproducible offline Thorn recipe emitting `bin/just`, `bin/blood-just`, `just.1`, and shell completions |
| `.github/workflows/` | Multi-platform CI (`linux-x86_64`, `linux-arm64`, `macos-arm64`) and drop-in GitHub Releases |

## Drop-in Installation

### From source (recommended on hosts with Blood)

```sh
scripts/build-release.sh /tmp/blood-just
/tmp/blood-just install              # installs into ~/.local (or pass a custom prefix, e.g. `install /usr/local`)
```

This installs `~/.local/bin/just`, a `blood-just` symlink, `just.1` man page,
and completions for `bash`, `zsh`, `fish`, and `elvish`. Remove with
`just uninstall`.

### Via Thorn (reproducible offline build)

```sh
out=$(thorn build)
ls "$out/bin" "$out/share/man/man1"
```

The Thorn output tree contains `bin/just`, `bin/blood-just -> just`,
`share/man/man1/just.1`, and `bash`/`zsh`/`fish`/`elvish` completion scripts.

### From GitHub Releases / mise

Tagged releases publish `blood-just-<tag>-<target>.tar.gz` archives
(`linux-x86_64`, `linux-arm64`, `macos-arm64`) with `just`, `just.1`,
completions, and `SHA256SUMS.txt`:

```sh
mise use -g github:adonm/blood-just
```

## Building

Requires Blood 0.0.22 or later. The regex engine is vendored under
`vendor/regex` so builds require no network access.

```sh
scripts/build-release.sh blood-just
```

`scripts/build-release.sh` runs an instrumented full-LTO build, collects a
deterministic PGO profile, and links the final `--opt z --strip-blame`
binary with PGO, LLD ICF, function merging, non-PIE layout, and section-note
stripping. If Clang, `ld.lld`, or `llvm-profdata` is unavailable, it falls
back to `blood build --strip-blame --opt z`.

Pass `--db` to keep the Blood store outside the tree (default:
`${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main`; override via
`BLOOD_JUST_DB`):

```sh
blood --db "$HOME/.cache/blood-just/store-main" check --all-errors
blood --db "$HOME/.cache/blood-just/store-main" build --opt z --strip-blame -o blood-just
```

### Reproducible build with Thorn

On Linux x86-64, `thorn.js` pins Blood 0.0.22 and a minimal Clang 19/LLD
seed with verified hashes in `thorn.lock`:

```sh
out=$(thorn build)
cp "$out/bin/blood-just" ./blood-just
./blood-just --version
```

### Binary size

Measured on Linux x86-64 with Blood 0.0.22:

| Binary | Size | Exact bytes |
|---|---:|---:|
| `blood-just` release (full LTO + PGO + LLD, stripped) | 2.34 MB | 2,343,672 |
| `blood-just` reproducible Thorn build (Clang 19 + LTO/PGO) | 2.65 MB | 2,651,256 |
| upstream `just` 1.60 release (stripped) | 6.23 MB | 6,233,184 |
| upstream `just` 1.60 release | 6.88 MB | 6,882,592 |

The host release binary is **62% smaller** than a stripped upstream release
(**66% smaller** than unstripped) while including `[parallel]` task
scheduling, POSIX signal handling, completions, man page, changelog, and
stdlib SIMD-accelerated SHA-256 and BLAKE3.

## Testing & Benchmarks

Run the full native Blood test suite (no pre-built binary or external tools
required):

```sh
blood --db "$HOME/.cache/blood-just/store-main" test src/tests/
```

Run against a compiled binary or live-diff against upstream `just`:

```sh
JUST_BIN=./blood-just blood --db "$HOME/.cache/blood-just/store-main" test src/tests/
UPSTREAM_JUST=/path/to/just JUST_BIN=./blood-just \
  blood --db "$HOME/.cache/blood-just/store-main" test src/tests/diff/ src/tests/fuzz_tests.blood
```

Run native microbenchmarks (`blood bench`) or end-to-end subprocess
benchmarks (`scripts/bench.blood`):

```sh
blood --db "$HOME/.cache/blood-just/store-main" bench
blood --db "$HOME/.cache/blood-just/store-main" run --release scripts/bench.blood -- \
  --blood ./blood-just --just /path/to/just
```

## Performance

Measured against upstream `just` 1.60 on the same host via
`scripts/bench.blood` (warm cache, median subprocess wall time):

| Workload | `blood-just` | upstream `just` | Ratio |
|---|---:|---:|---:|
| `--version` | 0.47 ms | 0.87 ms | 0.54x |
| `--list` small justfile | 0.64 ms | 1.46 ms | 0.43x |
| `--evaluate` small | 0.65 ms | 1.34 ms | 0.48x |
| `--dry-run` small | 0.81 ms | 1.31 ms | 0.62x |
| `--list` 300 recipes | 1.45 ms | 4.04 ms | 0.36x |
| `--variables` 300 recipes | 1.39 ms | 3.26 ms | 0.43x |
| `--dump` 300 recipes | 2.02 ms | 4.08 ms | 0.50x |
| `--dump --dump-format json` 300 recipes | 1.54 ms | 3.45 ms | 0.45x |
| `--list` 200 recipes + 200 aliases | 1.04 ms | 2.43 ms | 0.43x |
| `--list` 400-recipe dependency chain | 1.27 ms | 3.22 ms | 0.39x |
| `--fmt --check` 6400 lines | 1.58 ms | 5.47 ms | 0.29x |

In-process microbenchmarks (`blood bench`, 300-recipe justfile):

| Benchmark | Median | Peak RSS |
|---|---:|---:|
| `bench_lex_large` | 81.6 µs | 3.1 MiB |
| `bench_parse_large` | 184.0 µs | 4.2 MiB |
| `bench_list_large` | 52.2 µs | 3.4 MiB |
| `bench_json_large` | 74.9 µs | 3.5 MiB |
| `bench_format_large` | 291.5 µs | 3.4 MiB |
| `bench_semver_match` | 57.0 ns | 2.3 MiB |

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).

This is a clean-room-style pure-Blood reimplementation of the behavior of
[casey/just](https://github.com/casey/just). Upstream `just` and its
embedded changelog/completion scripts/man page are distributed under
CC0-1.0; the original project is by Casey Rodarmor and contributors.
