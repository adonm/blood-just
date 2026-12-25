# Differential test notes

`scripts/differential_test.py` is a deterministic differential harness comparing
blood-just with an upstream `just` 1.60 binary. It builds one fixture per case,
copies it to separate writable directories for each binary, runs identical
invocations with a minimal environment (`PATH`, per-side `HOME`/`TMPDIR`,
`LANG=C`, `LC_ALL=C`, `TZ=UTC`), and compares exit status, stdout, and stderr.

Normalization is limited to replacing the per-side fixture root with `<ROOT>`.
Invocations that exercise wall-clock output can opt into timestamp
normalization; those are the only uses in the corpus. Randomness (UUID/choose)
is checked by shape/length rather than literal value.

Run:

```sh
scripts/differential_test.py --blood ./blood-just --just just
```

## Current status

All 183 targeted cases (749 invocations) pass, as do the seeded randomized
runs used during the conformance pass:

- `--cases 300 --seed 1`: 483 cases, 3336 invocations — all matched
- `--cases 200 --seed 2`: 383 cases, 2475 invocations — all matched
- `--cases 500 --seed 3`: 683 cases, 5175 invocations — all matched
- `--cases 300 --seed 4`: 483 cases, 3435 invocations — all matched

The sections below are the historical baseline findings that drove the
conformance fixes. They are kept as minimized repro documentation; the
harness no longer reports mismatches against current `main`.

## Baseline corpus and observed status (before fixes)

183 targeted cases plus seeded randomized cases:

- Targeted only (`--cases 0`): 183 cases, 749 invocations, 1498 process runs.
  64 mismatched cases / 148 mismatched invocations (exit 1).
- `--cases 300 --seed 1`: 483 cases, 3336 invocations, 6672 process runs.
  346 mismatched cases / 741 mismatched invocations (exit 1).
- `--cases 200 --seed 2`: 383 cases, 2475 invocations, 4950 process runs.
  250 mismatched cases / 527 mismatched invocations (exit 1).

All 500 generated random justfiles were checked to parse and list
successfully under upstream `--unstable --list`; the generator enforces
required/default/variadic parameter ordering and avoids negative/unparenthesized
comparison conditions outside `set lists`. A seeded repeat of the same command
produced identical case/mismatch counts.

All mismatches observed in both seeds were minimized into the targeted suite
and map to the discrepancies below. No unexplained mismatch was left in the
classification passes. Most random-case mismatch volume came from the
systematic formatter-diff/`--fmt` path issue, JSON key ordering, attribute
ordering, and list comment alignment; ordinary recipe execution and module
imports matched.

Targeted cases that pass include dotenv loading/parsing/precedence, settings
conflict checks, imported/glob modules in ordinary use, option parsing,
`--evaluate` formats, `--completions` scripts, `--man`/`--changelog`,
`--init`/`--edit`/`--choose`/`--command`, `--search` directory arguments,
working-directory/line-continuation/guard basics, and most parser errors.

## Historical baseline discrepancies (all fixed on current main)

The minimal repros below were captured against the pre-conformance binary and
drove the fixes merged in the second optimization/conformance pass. They do
not describe current `main`; the targeted and seeded harness runs above all
pass. Categories fixed:

- Unicode-safe string/case builtins, `replace_regex` capture expansion,
  semver requirement parsing/validation, `join` empty-component handling, and
  removal of the extra `state_directory()` builtin.
- Multi-line interpolation formatting, Patience/Myers unified diff ordering,
  absolute formatter paths, upstream attribute ordering, global list
  alignment and alias signatures, `--usage` ordering/errors, and upstream JSON
  key ordering.
- CLI enum/argument validation, strict boolean env vars, full clap-compatible
  help/errors, dynamic fish/bash/zsh completion behavior, inline-module
  instability checks, import duplicate diagnostics, override/recipe validation
  before backticks, executable shebang scripts, and OS error suffixes/spans.

The original discrepancy descriptions are retained below as regression repro
documentation.

### Crashes (blood runtime trap, exit 101)

Blood traps on non-ASCII input in several byte-wise string helpers and in
`--evaluate` formatting:

- `x := 'café'` with `--evaluate` -> exit 101
  (`blood trap: requires_violation`); upstream prints `x := "café"`.
  `--evaluate x` alone succeeds for a plain string.
- `x := uppercase('café')` with `--evaluate x` -> exit 101; upstream `CAFÉ`.
  Same crash for `lowercase('CAFÉ')`, `capitalize('éclair')`,
  `snakecase('café au lait')`, `titlecase('café au lait')`,
  `shoutysnakecase`/`uppercamelcase`, and `show(['café'])`.
- `--evaluate` (all variables) panics whenever a printed value contains
  non-ASCII, including `x := show(['café'])` and `x := 'abcé'`.

### Evaluator / built-in functions

- `replace_regex` does not expand capture replacements or `$$`:
  `replace_regex('foo123bar456', '([0-9]+)', '[$1]')` -> blood
  `foo[$1]bar[$1]`; upstream `foo[123]bar[456]`. `$$` -> blood `a$$c`,
  upstream `a$c`; named groups and positional `$4$3$2$1` also stay literal.
- `semver_matches` semantics and validation:
  - `=1.2.3`: blood false, upstream true (`=` prefix is not stripped).
  - `1.2.*`: blood false, upstream true.
  - `^0.2.3` vs `0.3.0`: blood true, upstream false.
  - prerelease `1.2.3-alpha` with `>=1.0.0`: blood true, upstream false.
  - invalid inputs do not error: `semver_matches('1.2', '>=1.0.0')` ->
    blood `true`; `semver_matches('1.2.3', 'not-a-ver')` -> blood `false`;
    empty requirement `''` -> blood `true`. Upstream reports
    `error: invalid semver version|requirement: ...` with source span.
- `join` drops a trailing slash for an empty final/only component:
  `join('/x', '')` -> blood `/x`, upstream `/x/`; `join('x', '')` -> blood
  `x`, upstream `x/`. (`join('', 'x')` matches.) This also changes downstream
  hashes such as `blake3(join('/foo...', ''))`.
- Case conversion splits acronym/digit runs differently:
  `shoutysnakecase('UP lower')` -> blood `U_P_LOWER`, upstream `UP_LOWER`;
  `kebabcase('XMLHttpRequest')` -> blood `x-m-l-http-request`, upstream
  `xml-http-request`; `titlecase('XMLHttpRequest')` -> blood
  `X M L Http Request`, upstream `Xml Http Request`; `uppercamelcase` ->
  blood `XMLHttpRequest`, upstream `XmlHttpRequest`; `lowercamelcase` ->
  blood `xMLHttpRequest`, upstream `xmlHttpRequest`.
- Extra function accepted by blood: `state_directory()` returns a path;
  upstream `just` 1.60 fails with `error: call to undefined function
  `state_directory``.

### Formatter, dump, and show

- Formatter corrupts multi-line interpolations in recipe bodies:
  ```just
  @paren:
    @echo {{
      'a'
    + 'b'
    }}
  ```
  `--fmt` writes a valid first body line followed by bogus top-level lines
  `'a'`, `+ 'b'`, `}}`; a subsequent `--fmt --check` fails with
  `unexpected closing delimiter`. `--dump` similarly emits the extra lines.
- `--fmt --check` diff output is not a minimal unified diff: blood marks
  unchanged lines as removed and re-added with no context; upstream keeps
  context lines. `--fmt`/`--fmt --check` stderr uses the relative path
  `justfile`; upstream prints the absolute path (`wrote justfile to
  <path>`, `formatted file <path> differs from original`).
- Multiple attributes are stored/printed in source order instead of
  upstream's sorted order. Affects `--dump`, `--show`, `--fmt` output, JSON
  `attributes`, e.g. `[group('g')] [doc('Recipe doc')] [private]
  [no-exit-message]` dumps as source order rather than upstream's
  `[doc] [group] [no-exit-message] [private]`. Multiple `[arg(...)]`
  attributes sort differently (upstream by internal field ordering).
- `--show` drops the leading braces of escaped literal braces:
  `@echo '{{{{literal-braces}}}}'` -> blood shows `{{literal-braces}}}}`,
  upstream shows the source unchanged.
- `--show` prints `[dotenv]` instead of `[dotenv(path='.foo.env')]`.
- Shebang recipe temp script is not executable (`0600` in blood):
  `@foo:\n  #!/bin/sh\n  if [ -x "$0" ]; then echo exec; else echo noexec; fi`
  prints `noexec` under blood and `exec` under upstream; `test -x "$0" && ...`
  makes the blood recipe fail with exit 1.

### JSON serialization

- JSON object key order differs at every level (top-level keys are
  alphabetical in blood; upstream uses struct/BTreeMap order; assignment and
  module maps are insertion-ordered vs sorted). Same parsed value, different
  bytes.
- Logical `&&` AST serializes with a duplicated tag:
  `set unstable\nset lists\nx := 'a' && 'b'` with `--dump --dump-format json`
  gives blood `["and","and","a","b"]`; upstream `["and","a","b"]`. `||`
  serializes correctly.
- Alias to a module recipe serializes a qualified target:
  `mod m\nalias r := m::inner` -> blood `"target":"m::inner"`; upstream
  `"target":"inner"`.
- Attribute arrays follow source order in blood vs sorted order upstream
  (same root cause as attribute ordering above).

### Modules, imports, overrides, validation order

- Nested inline modules enabled only by `set unstable` (no `--unstable` flag):
  upstream rejects (`inline modules are currently unstable...`); blood runs
  them. Top-level inline modules with `set unstable` work in both.
- `--summary` with a user-defined function in an imported file: upstream
  prints the recipe summary; blood exits 1 with `user-defined functions are
  currently unstable...`.
- `import` duplicate recipe diagnostic is reversed: for root `@helper` plus
  `import 'base.just'` defining `@helper`, upstream says first defined line 2,
  redefined line 4 at `justfile:4:2`; blood says first defined line 4,
  redefined line 2 at `base.just:2:2`.
- With `set allow-duplicate-recipes` and a parent recipe overriding an
  imported one, `--list` prints the parent recipe twice in blood; upstream
  prints it once.
- Unknown override is not validated before evaluating top-level backticks:
  justfile with `z := \`exit 1\`` and invocation `unknown=1 show` -> upstream
  errors `variable `unknown` overridden...`; blood evaluates `z` and reports
  `backtick failed with exit code 1`.
- `--dump x=cli z=Z` -> upstream exits 1 with `--dump` used with unexpected
  overrides; blood ignores overrides and dumps with exit 0.
- Positional recipe-name validation also happens after top-level backticks:
  with `--shell sh --shell-arg -c --clear-shell-args foo arg` and an
  unresolvable backtick assignment, upstream reports missing recipe `arg`;
  blood runs the backtick with the shell args cleared and reports a shell
  error.
- `set export` / assignment + `unexport NAME`: upstream rejects any assigned
  variable also named in `unexport` (`variable B is both exported and
  unexported`, even without `set export`); blood accepts and runs.

### List output formatting

- Trailing doc/alias comment alignment uses a per-group width in blood;
  upstream aligns the `#` column across the entire listing (including recipes
  in other groups and alias rows):
  ```just
  # long doc
  [group('g')]
  @longer_recipe_name:
    @echo long
  # short doc
  [group('g')]
  @short:
    @echo short
  # target doc
  @target arg='default' *rest:
    @echo {{arg}} {{rest}}
  alias t := target
  ```
  upstream pads the `[g]` comment column to the `target ...` signature width;
  blood pads only to `longer_recipe_name` (and emits a trailing space with
  `--alias-style left`).
- Alias listing omits the target recipe's parameter signature: for
  `mod m\nalias r := m::inner` (`inner x='y'`), upstream lists
  `r x='y' # alias for m::inner`; blood lists `r     # alias for
  m::inner`. With `--alias-style separate`, upstream lists
  `t arg='default' *rest # alias for target` while blood lists only `t`.
- Module/alias spacing in `--list --list-submodules` differs similarly
  (`foo       # [alias: f]` upstream vs `foo # [alias: f]` blood;
  `root_alias # ...` vs `root_alias  # ...`).

### `--usage`

- No recipes: `--usage` -> upstream prints nothing to stdout and
  `module contains no recipes` to stderr (exit 0); blood prints `Usage:` on
  stdout and nothing on stderr.
- `--usage` over all recipes orders each recipe's arguments before options;
  blood interleaves options by parameter order (e.g. `-a` between `b` and
  `[rest...]`).
- `--usage cmd extra` (unknown module path): upstream says `justfile does not
  contain submodule `cmd extra`` with a suggestion; blood says `justfile does
  not contain recipe `cmd extra``.

### CLI validation, env coercion, help, completions

- Invalid option values are silently accepted and execution continues with
  exit 0: `--jobs abc foo` (upstream exit 2), `--dump-format bogus --dump`,
  `--evaluate-format bogus --evaluate`, `--color bogus foo`,
  `--alias-style bogus --list`.
- `--fmt-files --check` with no files: upstream exit 2 required-value error;
  blood exit 0. `--fmt extra`: upstream errors `--format` used with unexpected
  argument `extra`; blood formats and ignores it.
- `--shell-command echo hi` without `--command`: upstream clap dependency
  error; blood treats `echo hi` as a recipe name and exits 1.
- `--show` with no recipe, `--completions` with no shell, `--check` without
  `--fmt`: exit statuses/messages differ (blood 1 vs upstream 2 for
  `--show`; missing value/usage text differs for the others).
- Environment booleans: upstream accepts only `true`/`false` for `JUST_QUIET`,
  `JUST_DRY_RUN`, `JUST_UNSTABLE`, `JUST_ALLOW_MISSING`; `=1` exits 2.
  Blood treats `1` as truthy and runs (or suppresses output).
- Top-level `--help`/`-h` output is compact (15 flags) in blood vs the full
  clap help (150 lines) upstream.
- Unknown/conflicting/invalid CLI errors omit upstream tips, usage lines, and
  possible-value lists (`--unexpected-option`, `-Z`, `--list --dump`,
  `--justfile` missing value, `--completions bad`, `--formatted`,
  `--completions bash extra` usage line).
- Dynamic completion (`JUST_COMPLETE=fish -- just ""`) differs substantially:
  upstream emits all flags and completions; blood emits only recipe/file
  completions and `--help`. For `JUST_COMPLETE=bash|zsh|bad`, upstream exits 2
  (`no completion generated`/unknown shell); blood prints completions and
  exits 0.

### Diagnostics and I/O errors

- `extraneous attributes` (plural, for 2+ attributes) -> blood always says
  `extraneous attribute`.
- Missing I/O errors drop the Rust OS suffix and/or source span:
  `read('missing.txt')` and `canonicalize('missing.txt')` -> blood
  `...: No such file or directory` vs upstream `...: No such file or
  directory (os error 2)`; same for missing `--justfile`, missing `[dotenv]`
  file, and nonexistent shell in backtick error (which also omits the
  `——▶ justfile:4:6` span block in blood).
- Regex error wording differs: `*` -> blood `a repetition has nothing before
  it to repeat` vs upstream `repetition operator missing expression`; `(`
  in `replace_regex` -> blood `a group needs `)`` vs upstream `unclosed
  group`.
- Parser expected-token errors use backticks in blood where upstream uses
  single quotes (`found `::`` vs `found '::'`; `found `@`` vs `found '@'`).
- After `--fmt --indentation '    '` a tab-indented body with over-indented
  nested line is diagnosed as `found a mix of tabs and spaces in leading
  whitespace...` in blood vs upstream `recipe line has extra leading
  whitespace`.
- `--show`/`--dump` etc path-context and most parse/semantic errors matched
  byte-for-byte; the differences above are the exceptions seen in the corpus.

## Coverage notes (not yet automated)

- Linux only; no Windows-specific settings/shell/powershell behavior.
- Signal handling (`[continue]`/signals), interactive TTY prompts beyond
  piped `[confirm]`, `[cache]`/`.justcache`, `--request` JSON protocol,
  highlighter, `--choose` without a chooser, and editor execution details are
  not part of the corpus.
- Wall-clock/date formats beyond UTC shape/ISO timestamp normalization,
  `JUST_TEMP...`/XDG edge cases, and very large justfiles/performance are out
  of scope for differential correctness.
- Upstream's 18 ignored tests and Windows-only tests are not mirrored; the
  upstream integration suite result is reported separately.
