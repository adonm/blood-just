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

Requires Blood 0.0.22 or later.

```sh
blood check --all-errors
blood build -o blood-just
```

The package entry point is `just.main`.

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
