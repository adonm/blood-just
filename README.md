# blood-just

[![BloodPkg](https://bloodpkg.org/badge/adonm/blood-just.svg)](https://bloodpkg.org/pkg/adonm/blood-just/)

A pure-[Blood](https://github.com/anomalyco/blood) drop-in implementation of
[`just`](https://github.com/casey/just) **1.60.0**: recipes, `[parallel]`
dependencies and `--jobs`, POSIX signal supervision and `[continue]`,
expressions, modules, dotenv, formatting, JSON dumping, shell completions,
man page, changelog, and recipe caching.

Zero `unsafe`, zero custom FFI, zero Python or Rust tooling—all source,
tests, fuzzers, and benchmarks are written in Blood.

![blood-just vs upstream just 1.60.0 benchmarks and binary size](docs/benchmarks.svg)

## Install

### From GitHub Releases / mise

Tagged releases ship drop-in tarballs (`linux-x86_64`, `linux-arm64`,
`macos-arm64`) containing `just`, `just.1`, shell completions, and
`SHA256SUMS.txt`:

```sh
mise use -g github:adonm/blood-just
```

Or extract a release archive directly onto your `PATH`.

### From source (requires Blood 0.0.28+)

```sh
scripts/build-release.sh /tmp/blood-just
/tmp/blood-just install              # installs into ~/.local (pass a custom prefix as arg 1)
```

Installs `bin/just`, a `bin/blood-just` symlink, `share/man/man1/just.1`,
and completions for `bash`, `zsh`, `fish`, and `elvish`. Remove with
`just uninstall`.

### Reproducible offline build (Thorn)

On Linux x86-64, [`thorn.js`](thorn.js) pins Blood 0.0.25 and Clang 19/LLD
with verified hashes in [`thorn.lock`](thorn.lock):

```sh
out=$(thorn build)
"$out/bin/just" --version
```

The output tree contains `bin/just`, `bin/blood-just -> just`,
`share/man/man1/just.1`, and `bash`/`zsh`/`fish`/`elvish` completions.

## Conformance

| Suite | Result | Notes |
|---|---:|---|
| Native Blood suite (`blood test src/tests/`) | **329 / 329** | Unit, 183 diff cases (749 invocations), seeded fuzzers, 2,041 upstream integration invocations, 36 multi-step cache, 5 `[parallel]`/`--jobs`, 13 POSIX signal tests |
| Compiled binary suite (`JUST_BIN=... blood test`) | **329 / 329** | Exercises live OS signal delivery/forwarding and multi-process `[parallel]` |
| Live differential vs upstream (`UPSTREAM_JUST=...`) | **186 / 186** | Byte-for-byte exit code, stdout, and stderr parity on diff suite + seeded fuzzers |
| External upstream Rust suite (`cargo test --test integration`) | **1960 / 1961** + **17 / 17** ignored | Sole failure is `test_just_executable_function` expecting Cargo's `CARGO_BIN_EXE_just`; `signals::forwarding` hangs identically on upstream `just` where `/bin/sh` is `bash` and passes byte-for-byte in `signals_tests.blood` with `exec` |

## Architecture

![blood-just pure-Blood architecture](docs/architecture.svg)

| Path | Role |
|---|---|
| `src/main.blood`, `types.blood`, `util.blood` | CLI dispatch, signal supervisor entry, AST/config types, OS helpers |
| `src/cli/` | Argument/env parsing, validation, static & dynamic (`JUST_COMPLETE`) completions |
| `src/parse/` | Lexer, parser, attributes, module/import/glob loader |
| `src/analyze/` | Settings, static validation, assignment DAG, `.env` parser |
| `src/eval/` | Expression evaluator, stdlib-backed builtins (`sha256`, `blake3`, `uuid`, `pkg/regex`, `pkg/semver`) |
| `src/exec/` | Process execution, `[parallel]`/`--jobs` runner, `SignalBus`, recipe `[cache]` |
| `src/output/` | `--list`/`--show`/`--usage`/`--evaluate`, formatter, unified diff (`pkg/diff`), JSON, Markdown, DEFLATE `--man`/`--changelog` |
| `src/tests/` | In-process/binary test harness, diff suite, fuzzers, migrated upstream tests, `blood bench` |
| `justfile`, `scripts/` | Dogfooded tasks, full-LTO+PGO release builder, pure-Blood benchmark runner |

## Performance & Binary Size

Measured on Linux x86-64 (warm cache, median subprocess wall time via
`scripts/bench.blood`):

| Workload | `blood-just` | upstream `just` 1.60 | Speedup |
|---|---:|---:|---:|
| `--version` | 0.45 ms | 0.88 ms | 2.0× |
| `--list` (small) | 0.58 ms | 1.52 ms | 2.6× |
| `--evaluate` (small) | 0.62 ms | 1.39 ms | 2.2× |
| `--dry-run` (small) | 0.67 ms | 1.39 ms | 2.1× |
| `--list` (300 recipes) | 1.46 ms | 4.00 ms | 2.7× |
| `--variables` (300 recipes) | 1.40 ms | 3.47 ms | 2.5× |
| `--dump` (300 recipes) | 2.18 ms | 4.19 ms | 1.9× |
| `--dump --dump-format json` (300 recipes) | 1.62 ms | 3.54 ms | 2.2× |
| `--list` (200 recipes + 200 aliases) | 1.30 ms | 2.47 ms | 1.9× |
| `--list` (400-recipe dep chain) | 1.34 ms | 3.09 ms | 2.3× |
| `--fmt --check` (6,400 lines) | 2.49 ms | 5.74 ms | 2.3× |

In-process microbenchmarks (`blood bench`, 300-recipe justfile): `bench_lex_large`
82.8 µs, `bench_parse_large` 187.3 µs, `bench_list_large` 52.2 µs,
`bench_json_large` 75.2 µs, `bench_format_large` 287.6 µs, `bench_semver_match`
40.1 ns.

| Binary (Linux x86-64, Blood 0.0.23) | Size | Exact bytes |
|---|---:|---:|
| `blood-just` release (full LTO + PGO + LLD) | **1.91 MB** | 1,909,808 |
| `blood-just` reproducible Thorn build (Clang 19) | **2.09 MB** | 2,093,184 |
| upstream `just` 1.60 (stripped) | 6.23 MB | 6,233,184 |
| upstream `just` 1.60 (unstripped) | 6.88 MB | 6,882,592 |

## Development

```sh
just check                                       # type-check all sources and tests
just test                                        # run all 329 tests in-process
just test-bin ~/.local/bin/just                  # run all 329 tests against a built binary
just diff /path/to/upstream/just ~/.local/bin/just   # live diff + fuzzer vs upstream
just bench /path/to/upstream/just ~/.local/bin/just  # reproduce benchmark table
just microbench                                  # run `blood bench` microbenchmarks
```

To keep the Blood store outside the tree when invoking `blood` directly, pass
`--db "${XDG_CACHE_HOME:-$HOME/.cache}/blood-just/store-main"`.

## License

Licensed under the Apache License, Version 2.0 ([LICENSE](LICENSE)).

Clean-room pure-Blood reimplementation of [casey/just](https://github.com/casey/just).
Upstream `just` and its embedded changelog, completion scripts, and man page are
distributed under CC0-1.0 by Casey Rodarmor and contributors.
