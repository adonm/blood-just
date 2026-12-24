#!/usr/bin/env python3
"""Deterministic differential test harness for blood-just vs upstream just.

Each case builds an isolated fixture directory, copies it for each binary,
runs identical CLI invocations with a minimal deterministic environment, and
compares exit status, stdout, and stderr.

Normalization is deliberately narrow:
  * the per-side temporary fixture root is replaced with <ROOT> (required
    because the two binaries must run in separate writable directories);
  * invocations can opt into `binary` (binary path -> <JUST>), `timestamp`
    (ISO timestamps -> <TIMESTAMP>), or `uuid` (UUIDs -> <UUID>) when the
    tested behavior is inherently time/process/binary-path dependent.

Usage:
  scripts/differential_test.py --blood ./blood-just --just just
  scripts/differential_test.py --seed 7 --cases 400 --filter regex
  scripts/differential_test.py --filter recipes/ --verbose

Exit status is 0 only when every selected invocation matches.
"""
from __future__ import annotations

import argparse
import dataclasses
import difflib
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterable

DEFAULT_TIMEOUT = 15.0


@dataclasses.dataclass
class Invocation:
    args: list[str]
    stdin: bytes = b""
    env: dict[str, str] = dataclasses.field(default_factory=dict)
    cwd: str = "."
    norm: frozenset[str] = frozenset()
    timeout: float = DEFAULT_TIMEOUT


@dataclasses.dataclass
class Case:
    name: str
    group: str
    files: dict[str, str | bytes]
    invocations: list[Invocation]
    executables: tuple[str, ...] = ()
    symlinks: dict[str, str] = dataclasses.field(default_factory=dict)

    @property
    def ident(self) -> str:
        return f"{self.group}/{self.name}"


@dataclasses.dataclass
class Outcome:
    rc: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool


@dataclasses.dataclass
class Mismatch:
    case: Case
    invocation_index: int
    invocation: Invocation
    blood_rc: int | None
    upstream_rc: int | None
    blood_stdout: bytes
    upstream_stdout: bytes
    blood_stderr: bytes
    upstream_stderr: bytes
    blood_timed_out: bool
    upstream_timed_out: bool


def inv(
    *args: str,
    stdin: str | bytes = "",
    env: dict[str, str] | None = None,
    cwd: str = ".",
    norm: Iterable[str] = (),
    timeout: float = DEFAULT_TIMEOUT,
) -> Invocation:
    if isinstance(stdin, str):
        stdin = stdin.encode()
    return Invocation(
        args=[str(a) for a in args],
        stdin=stdin,
        env=dict(env or {}),
        cwd=cwd,
        norm=frozenset(norm),
        timeout=timeout,
    )


def write_fixture(case: Case, root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for rel, data in case.files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding="utf-8", newline="")
    for rel in case.executables:
        (root / rel).chmod(0o755)
    for rel, target in case.symlinks.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            path.unlink()
        os.symlink(target, path)
    (root / "home").mkdir(exist_ok=True)
    (root / "tmp").mkdir(exist_ok=True)


def base_env(root: Path, invocation: Invocation) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(root / "home"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "C",
        "LC_ALL": "C",
        "TZ": "UTC",
    }
    env.update(invocation.env)
    return env


def run_binary(binary: str, root: Path, invocation: Invocation) -> Outcome:
    cwd = root / invocation.cwd
    try:
        proc = subprocess.run(
            [binary, *invocation.args],
            cwd=str(cwd),
            env=base_env(root, invocation),
            input=invocation.stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=invocation.timeout,
        )
        return Outcome(proc.returncode, proc.stdout, proc.stderr, False)
    except subprocess.TimeoutExpired as exc:
        return Outcome(None, exc.stdout or b"", exc.stderr or b"", True)


TIMESTAMP_RE = re.compile(
    rb"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
)
ISO_DATE_RE = re.compile(rb"\b\d{4}-\d{2}-\d{2}\b")
ISO_TIME_RE = re.compile(rb"\b\d{2}:\d{2}:\d{2}\b")
UUID_RE = re.compile(
    rb"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


def normalize(raw: bytes, root: Path, binary: str, invocation: Invocation) -> bytes:
    data = raw
    root_bytes = os.fsencode(str(root))
    data = data.replace(root_bytes, b"<ROOT>")
    real_root = os.path.realpath(root)
    if real_root != str(root):
        data = data.replace(os.fsencode(real_root), b"<ROOT>")
    if "binary" in invocation.norm:
        for path in {binary, os.path.realpath(binary)}:
            data = data.replace(os.fsencode(path), b"<JUST>")
    if "timestamp" in invocation.norm:
        data = TIMESTAMP_RE.sub(b"<TIMESTAMP>", data)
        data = ISO_DATE_RE.sub(b"<DATE>", data)
        data = ISO_TIME_RE.sub(b"<TIME>", data)
    if "uuid" in invocation.norm:
        data = UUID_RE.sub(b"<UUID>", data)
    return data


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", text)[:80].strip("-") or "case"


def printable(data: bytes) -> str:
    return data.decode("utf-8", errors="backslashreplace")


def format_diff(label: str, upstream: bytes, blood: bytes, max_lines: int) -> list[str]:
    if upstream == blood:
        return []
    a = printable(upstream).splitlines(keepends=True)
    b = printable(blood).splitlines(keepends=True)
    diff = list(
        difflib.unified_diff(
            a,
            b,
            fromfile=f"upstream/{label}",
            tofile=f"blood/{label}",
            lineterm="",
        )
    )
    lines = [line.rstrip("\n") for line in diff]
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more diff lines omitted)"]
    return lines


def run_case(
    case: Case,
    index: int,
    work_root: Path,
    blood: str,
    upstream: str,
) -> list[Mismatch]:
    base = work_root / f"{index:04d}-{slug(case.name)}"
    roots = {"blood": base / "blood", "upstream": base / "upstream"}
    write_fixture(case, roots["blood"])
    write_fixture(case, roots["upstream"])
    binaries = {"blood": blood, "upstream": upstream}
    mismatches: list[Mismatch] = []
    for inv_index, invocation in enumerate(case.invocations):
        outcomes: dict[str, Outcome] = {}
        for side in ("blood", "upstream"):
            outcomes[side] = run_binary(binaries[side], roots[side], invocation)
        b = outcomes["blood"]
        u = outcomes["upstream"]
        b_out = normalize(b.stdout, roots["blood"], blood, invocation)
        u_out = normalize(u.stdout, roots["upstream"], upstream, invocation)
        b_err = normalize(b.stderr, roots["blood"], blood, invocation)
        u_err = normalize(u.stderr, roots["upstream"], upstream, invocation)
        same = (
            b.rc == u.rc
            and b.timed_out == u.timed_out
            and b_out == u_out
            and b_err == u_err
        )
        if not same:
            mismatches.append(
                Mismatch(
                    case=case,
                    invocation_index=inv_index,
                    invocation=invocation,
                    blood_rc=b.rc,
                    upstream_rc=u.rc,
                    blood_stdout=b_out,
                    upstream_stdout=u_out,
                    blood_stderr=b_err,
                    upstream_stderr=u_err,
                    blood_timed_out=b.timed_out,
                    upstream_timed_out=u.timed_out,
                )
            )
    return mismatches


def print_mismatch(m: Mismatch, work_root: Path, max_diff_lines: int) -> None:
    inv = m.invocation
    print(f"\n=== MISMATCH {m.case.ident} [invocation {m.invocation_index}] ===")
    print(f"args: {inv.args!r}  cwd: {inv.cwd!r}  stdin: {inv.stdin!r}  env: {inv.env!r}")
    if inv.norm:
        print(f"normalizations: {sorted(inv.norm)}")
    if m.blood_timed_out or m.upstream_timed_out:
        print(f"timeout: blood={m.blood_timed_out} upstream={m.upstream_timed_out}")
    if m.blood_rc != m.upstream_rc:
        print(f"exit status: upstream={m.upstream_rc} blood={m.blood_rc}")
    for label, up, bl in (
        ("stdout", m.upstream_stdout, m.blood_stdout),
        ("stderr", m.upstream_stderr, m.blood_stderr),
    ):
        lines = format_diff(label, up, bl, max_diff_lines)
        if lines:
            print("\n".join(lines))
    justfile = m.case.files.get("justfile")
    if isinstance(justfile, str) and len(justfile) <= 1200:
        print("--- justfile ---")
        print(justfile, end="" if justfile.endswith("\n") else "\n")
    elif len(m.case.files) > 1:
        print(f"--- fixture files: {sorted(m.case.files)} ---")


def make_targeted_cases() -> list[Case]:
    cases: list[Case] = []

    def add(
        name: str,
        group: str,
        files: str | dict[str, str | bytes],
        *invs: Invocation,
        executables: Iterable[str] = (),
        symlinks: dict[str, str] | None = None,
    ) -> None:
        if isinstance(files, str):
            files = {"justfile": files}
        cases.append(
            Case(
                name=name,
                group=group,
                files=dict(files),
                invocations=list(invs),
                executables=tuple(executables),
                symlinks=dict(symlinks or {}),
            )
        )

    # ------------------------------------------------------------------
    # basics
    # ------------------------------------------------------------------
    add(
        "default-recipe",
        "basics",
        "default:\n  echo hello\n",
        inv(),
        inv("--dry-run"),
        inv("--quiet"),
        inv("-q"),
        inv("--verbose"),
    )

    add(
        "recipe-order-and-list",
        "basics",
        "alpha:\n  @echo A\n\nbeta x:\n  @echo {{x}}\n\ngamma: alpha\n  @echo G\n",
        inv("--list"),
        inv("--summary"),
        inv("--usage"),
        inv("--variables"),
        inv("--groups"),
        inv("--list", "--unsorted"),
        inv("--list", "--list-heading", "Recipes:"),
        inv("--list", "--list-prefix", ">> "),
        inv("--list", "--no-aliases"),
    )

    add(
        "no-recipes",
        "basics",
        "# just a comment\nx := '1'\n",
        inv(),
        inv("--list"),
        inv("--summary"),
        inv("--usage"),
        inv("--variables"),
        inv("--groups"),
        inv("--evaluate"),
        inv("--dump"),
    )

    add(
        "no-justfile",
        "basics",
        {"sub/.keep": ""},
        inv(),
        inv("--list"),
        inv("--evaluate"),
        inv("--dump"),
        inv(cwd="sub"),
        inv("--justfile", "missing.just", "--list"),
    )

    add(
        "unknown-recipe-errors",
        "basics",
        "hello:\n  @echo hi\nhelloooooo:\n  @echo long\n",
        inv("hell"),
        inv("--show", "hell"),
        inv("--show", "helloooooo"),
        inv("hello", "--unexpected"),
        inv("hello", "extra"),
        inv("nonexistent-xyz"),
    )

    add(
        "exit-statuses",
        "basics",
        "fail:\n  @exit 7\nok:\n  @exit 0\nline:\n  @false\n",
        inv("fail"),
        inv("ok"),
        inv("line"),
        inv("--quiet", "fail"),
        inv("--no-exit-message", "fail"),
    )

    add(
        "stdin-justfile",
        "basics",
        {},
        inv("--justfile", "-", "--list", stdin="foo:\n  @echo FOO\n"),
        inv("--justfile", "-", "foo", stdin="foo:\n  @echo FOO\n"),
        inv("--justfile", "-", "--dump", stdin="x := 'a' + 'b'\nfoo:\n  @echo {{x}}\n"),
        inv("--justfile", "-", "--evaluate", stdin="x := 'a'\n"),
        inv("--justfile", "-", "--list", stdin=""),
    )

    add(
        "justfile-search",
        "basics",
        {
            "justfile": "root:\n  @echo root\n",
            "sub/Justfile": "sub:\n  @echo sub\n",
            "sub/deep/justfile": "deep:\n  @echo deep\n",
            "other.just": "other:\n  @echo other\n",
            "custom.named": "custom:\n  @echo custom\n",
        },
        inv(cwd="sub"),
        inv(cwd="sub/deep"),
        inv("--justfile", "other.just", "other"),
        inv("--justfile-name", "custom.named", "custom"),
        inv("--justfile-name", "nope", "--list"),
        inv("--working-directory", "sub", "sub"),
        inv("--ceiling", "sub", "--list", cwd="sub/deep"),
    )

    add(
        "host-functions",
        "basics",
        """
a := arch()
o := os()
f := os_family()
n := num_cpus()
v := just_version()
p := if just_pid() != '' { 'pid' } else { 'no-pid' }
e := if just_executable() != '' { 'exe' } else { 'no-exe' }
default:
  @echo {{a}} {{o}} {{f}} {{v}} {{p}} {{e}}
  @echo {{n}}
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "path-context-functions",
        "basics",
        {
            "justfile": """
a := justfile()
b := justfile_directory()
c := invocation_directory()
d := module_directory()
e := source_directory()
f := module_file()
g := source_file()
h := module_path()
i := recipe_name()
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}|{{h}}|{{i}}'
""",
            "sub/.keep": "",
        },
        inv(),
        inv(cwd="sub"),
        inv("--evaluate"),
        inv("--dump", "--dump-format", "json"),
    )

    add(
        "env-and-which-functions",
        "basics",
        {
            "tool": "#!/bin/sh\necho tool\n",
            "justfile": """
a := env('SET_VAR')
b := env_var_or_default('UNSET_VAR', 'fallback')
c := env('SET_VAR', 'fallback')
d := which('sh')
e := which('definitely-not-a-real-binary-xyz')
f := which('./tool')
r := require('sh')
default:
  @echo "{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{r}}"
""",
        },
        inv(),
        inv("--evaluate"),
        inv(env={"SET_VAR": "value"}),
        inv("--evaluate", env={"SET_VAR": "value"}),
        executables=("tool",),
    )

    add(
        "env-missing-errors",
        "basics",
        "a := env_var('DEFINITELY_UNSET_XYZ')\ndefault:\n  @echo {{a}}\n",
        inv(),
        inv("--evaluate"),
        inv("--evaluate", env={"DEFINITELY_UNSET_XYZ": ""}),
    )

    add(
        "datetime-uuid-choose-shapes",
        "basics",
        """
d1 := len(datetime('%Y-%m-%d'))
d2 := len(datetime_utc('%Y-%m-%d'))
d3 := datetime_utc('%Y')
u := len(uuid())
c1 := len(choose('5', 'abc'))
c2 := len(choose('0', 'abc'))
c3 := if choose('8', 'xyz') =~ '^[xyz]{8}$' { 'shape' } else { 'bad' }
default:
  @echo {{d1}} {{d2}} {{d3}} {{u}} {{c1}} {{c2}} {{c3}}
""",
        inv(),
        inv("--evaluate"),
        inv("--evaluate", norm=("timestamp",)),
    )

    add(
        "datetime-values-normalized",
        "basics",
        """
a := datetime_utc('%Y-%m-%dT%H:%M:%SZ')
b := datetime('%Y-%m-%d %H:%M:%S')
c := datetime_utc('%Y%m%d')
default:
  @echo {{a}}
  @echo {{b}}
  @echo len={{len(c)}}
""",
        inv(norm=("timestamp",)),
    )

    add(
        "color-style",
        "basics",
        """
default:
  @echo {{ style('red', 'x') }}
  @echo {{ style(['bold', 'blue'], 'y') }}
  @echo {{ style('underline') }}z
""",
        inv(),
        inv("--color", "always"),
        inv("--color", "never"),
        inv("--color", "always", "--evaluate"),
        inv("--color", "always", "--dump"),
    )

    add(
        "constants",
        "basics",
        """
a := HEX + HEXLOWER + HEXUPPER
b := PATH_SEP + PATH_VAR_SEP
c := if BOLD != '' && NORMAL != '' && CLEAR != '' { 'constants' } else { 'missing' }
default:
  @echo {{a}} {{b}} {{c}}
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "help-and-version",
        "basics",
        "foo:\n  @echo foo\n",
        inv("--version"),
        inv("-V"),
        inv("--help"),
        inv("-h"),
        inv("--unexpected-option"),
        inv("--jobs", "0", "foo"),
        inv("--jobs", "abc", "foo"),
        inv("--completions"),
        inv("--evaluate", "a", "b"),
    )

    # ------------------------------------------------------------------
    # expressions
    # ------------------------------------------------------------------
    add(
        "operators-strings-conditionals",
        "expressions",
        """
a := 'foo' + 'bar'
b := 'foo' + ''
c := '' + 'bar'
d := 'ab' == 'a' + 'b'
e := 'ab' != 'cd'
f := if 'a' == 'a' { 'then' } else { 'else' }
g := if 'a' != 'a' { 'x' } else { 'y' }
h := if 'ab' =~ '^a' { 'match' } else { 'no' }
i := if 'ab' !~ '^b' { 'mismatch' } else { 'no' }
j := if 'abc' =~ 'b' { 'substr' } else { 'no' }
k := '!' + 'x'
l := (('a' + 'b') + 'c')
m := '/abs' / 'path'
n := 'a' / 'b' / 'c'
o := ('a' / ('b' / 'c'))
p := if 'a' != 'b' { 'not' } else { 'bad' }
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}|{{h}}|{{i}}|{{j}}|{{k}}|{{l}}|{{m}}|{{n}}|{{o}}|{{p}}'
""",
        inv(),
        inv("--evaluate"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
    )

    add(
        "heredoc-strings-and-escapes",
        "expressions",
        '''
a := """
  line1
    line2
  """
b := """\\
  joined
  lines
  """
c := "tab\\there\\nnewline\\u{41}"
d := 'raw\\nnot-escape'
e := x"shell ${NO_SUCH_VAR_XYZ}"
default:
  @printf '%s|%s|%s|%s\\n' '{{a}}' '{{b}}' '{{c}}' '{{d}}'
''',
        inv(),
        inv("--evaluate"),
    )

    add(
        "lists-operations",
        "expressions",
        """
set unstable
set lists
a := []
b := ['x', 'y']
c := b ++ ['z']
d := b + 'z'
e := b / 'dir'
f := b && 'rhs'
g := a || 'fallback'
h := b || 'ignored'
i := show(b)
j := quote(b)
k := split('a b, c', ',')
l := split('  a  b ')
m := join_list(['a', 'b', 'c'], '-')
n := len(b)
o := append('.c', ['x', 'y'])
p := prepend('pre-', ['x', 'y'])
q := bool('true')
r := bool('false')
s := assert(b, 'fail')
t := split('abc', '')
u := if !('a' == 'b') { 'neg' } else { 'bad' }
default:
  @echo '{{show(a)}}'
  @echo '{{show(c)}}'
  @echo '{{show(d)}}'
  @echo '{{show(e)}}'
  @echo '{{show(f)}}|{{show(g)}}|{{show(h)}}'
  @echo '{{i}}|{{j}}'
  @echo '{{show(k)}}|{{show(l)}}'
  @echo '{{m}}|{{n}}|{{show(o)}}|{{show(p)}}|{{show(q)}}|{{show(r)}}|{{show(s)}}|{{show(t)}}|{{u}}'
""",
        inv(),
        inv("--evaluate"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
    )

    add(
        "lists-requires-unstable",
        "expressions",
        "set lists\ndefault:\n  @echo hi\n",
        inv(),
        inv("--unstable"),
    )

    add(
        "logical-requires-lists",
        "expressions",
        "x := 'foo' && 'bar'\ndefault:\n  @echo {{x}}\n",
        inv(),
        inv("--unstable"),
    )

    for label, expr in [
        ("empty-plus", "[] + 'x'"),
        ("unequal-plus", "['a', 'b'] + ['c']"),
        ("split-list", "split(['a'], ',')"),
        ("join-list-sep", "join_list(['a'], [','])"),
        ("bool-invalid", "bool('maybe')"),
        ("bool-multi", "bool(['a', 'b'])"),
        ("show-without-lists", "show('a')"),
        ("join-list-without-lists", "join_list('a')"),
        ("split-without-lists", "split('a', ',')"),
    ]:
        add(
            f"lists-error-{label}",
            "expressions",
            f"set unstable\nset lists\nx := {expr}\ndefault:\n  @echo {{{{x}}}}\n"
            if "without-lists" not in label
            else f"x := {expr}\ndefault:\n  @echo {{{{x}}}}\n",
            inv(),
            inv("--evaluate"),
        )

    add(
        "regex-functions",
        "expressions",
        """
a := replace_regex('foo123bar456', '[0-9]+', 'N')
b := replace_regex('abc', 'b', 'X')
c := if 'abc' =~ '^a(b)c$' { 'match' } else { 'no' }
d := if 'abc' !~ '^b' { 'mismatch' } else { 'no' }
e := if 'aaa' =~ '^a{3}$' { 'quant' } else { 'no' }
f := if 'a1' =~ '\\d' { 'digit' } else { 'no' }
g := if 'foo BAR' =~ '(?i)bar' { 'icase' } else { 'no' }
h := if 'abc' =~ 'a|b' { 'alt' } else { 'no' }
i := if 'xyz' =~ '[[:alpha:]]' { 'posix' } else { 'no' }
j := replace_regex('aabb', 'a+', 'A')
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}|{{h}}|{{i}}|{{j}}'
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "regex-capture-replacement",
        "expressions",
        """
a := replace_regex('foo123bar456', '([0-9]+)', '[$1]')
b := replace_regex('abc', 'b', '$$')
c := replace_regex('a1b2', '(a)(1)(b)(2)', '$4$3$2$1')
d := replace_regex('abc', '(?P<x>b)', '<$x>')
default:
  @echo {{a}}
  @echo {{b}}
  @echo {{c}}
  @echo {{d}}
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "regex-invalid-unclosed",
        "expressions",
        "default:\n  echo {{ if '' =~ '(' { 'a' } else { 'b' } }}\n",
        inv(),
    )

    add(
        "regex-invalid-repetition",
        "expressions",
        "x := if '' =~ '*' { 'a' } else { 'b' }\ndefault:\n  echo {{x}}\n",
        inv(),
    )

    add(
        "regex-invalid-unopened",
        "expressions",
        "x := if '' =~ ')' { 'a' } else { 'b' }\ndefault:\n  echo {{x}}\n",
        inv(),
    )

    add(
        "regex-invalid-replace",
        "expressions",
        "x := replace_regex('abc', '(', 'x')\ndefault:\n  echo {{x}}\n",
        inv(),
    )

    add(
        "unicode-evaluate",
        "expressions",
        "x := 'café'\n@default:\n  @echo {{x}}\n",
        inv(),
        inv("--evaluate"),
        inv("--evaluate", "x"),
        inv("--dump"),
    )

    add(
        "unicode-case-functions",
        "expressions",
        """
a := uppercase('café')
b := lowercase('CAFÉ')
c := capitalize('éclair')
d := snakecase('café au lait')
e := kebabcase('café au lait')
f := shoutysnakecase('café')
g := titlecase('café au lait')
h := uppercamelcase('café')
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}|{{h}}'
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "case-conversion-edge-cases",
        "expressions",
        """
a := shoutysnakecase('UP lower')
b := snakecase('0123456789abcdef')
c := kebabcase('XMLHttpRequest')
d := snakecase('foo123Bar')
e := titlecase('fooBar_baz')
f := titlecase('XMLHttpRequest')
g := uppercamelcase('XMLHttpRequest')
h := lowercamelcase('XMLHttpRequest')
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}|{{h}}'
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "string-functions",
        "expressions",
        """
a := trim('  hi  ')
b := trim_start('  hi  ')
c := trim_end('  hi  ')
d := trim_start_match('foobarfoo', 'foo')
e := trim_start_matches('foofoofoo', 'foo')
f := trim_end_match('foobarfoo', 'foo')
g := trim_end_matches('foofoofoo', 'foo')
h := replace('a-b-a-b', 'a', 'X')
i := uppercase('aBc-é')
j := lowercase('aBc-É')
k := capitalize('hELLO')
l := snakecase('fooBar_baz-qux 123')
m := kebabcase('fooBar_baz-qux 123')
n := shoutysnakecase('fooBar_baz-qux 123')
o := shoutykebabcase('fooBar_baz-qux 123')
p := lowercamelcase('fooBar_baz-qux 123')
q := uppercamelcase('fooBar_baz-qux 123')
r := titlecase('fooBar_baz-qux 123')
s := encode_uri_component('a b/c?d=e&f#g~h_i.j-k')
t := if semver_matches('1.2.3', '>=1.0.0') == 'true' { 'yes' } else { 'no' }
u := if trim_end_match('', 'x') == '' { 'ok' } else { 'bad' }
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}'
  @echo '{{h}}|{{i}}|{{j}}|{{k}}'
  @echo '{{l}}|{{m}}|{{n}}|{{o}}|{{p}}|{{q}}|{{r}}'
  @echo '{{s}}|{{t}}|{{u}}'
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "hash-and-path-functions",
        "expressions",
        {
            "data.txt": "hello\n",
            "justfile": """
a := sha256('hello')
b := sha256('')
c := blake3('hello')
d := sha256_file('data.txt')
e := blake3_file('data.txt')
f := parent_directory('/foo/bar/baz.hello')
g := file_name('/foo/bar/baz.hello')
h := file_stem('/foo/bar/baz.hello')
i := extension('/foo/bar/baz.hello')
j := without_extension('/foo/bar/baz.hello')
k := without_extension('a.b.c')
l := clean('a/./b/../c//d')
m := join('a', 'b', 'c')
n := join('/a', '/b')
o := absolute_path('foo/../bar')
p := if path_exists('data.txt') { 'exists' } else { 'missing' }
q := if path_exists('nope') { 'exists' } else { 'missing' }
r := read('data.txt')
s := canonicalize('data.txt')
default:
  @echo '{{a}}|{{b}}|{{c}}'
  @echo '{{d}}|{{e}}'
  @echo '{{f}}|{{g}}|{{h}}|{{i}}|{{j}}|{{k}}|{{l}}|{{m}}|{{n}}|{{o}}|{{p}}|{{q}}'
  @echo '{{s}}'
  @printf '%s' '{{r}}'
""",
        },
        inv(),
        inv("--evaluate"),
    )

    add(
        "misc-functions-and-error",
        "expressions",
        """
set unstable
set lists

@dep:
  @echo "dep={{is_dependency()}}"

@main: dep
  @echo "main={{recipe_name()}} {{is_dependency()}} jobs={{num_jobs()}} abs={{absolute_path('a/../b')}}"

@err:
  @echo {{error('boom message')}}
""",
        inv("--jobs", "3", "main"),
        inv("--jobs", "3", "--dry-run", "main"),
        inv("err"),
        inv("--unstable", "err"),
        inv("--variables"),
    )

    add(
        "path-function-errors",
        "expressions",
        """
a := file_name('/')
b := extension('noext')
c := without_extension('')
d := parent_directory('/')
e := read('missing.txt')
f := canonicalize('missing.txt')
g := require('not-a-real-binary-xyz')
default:
  @echo {{a}} {{b}} {{c}} {{d}} {{e}} {{f}} {{g}}
""",
        inv(),
        inv("--evaluate", "a"),
        inv("--evaluate", "b"),
        inv("--evaluate", "c"),
        inv("--evaluate", "d"),
        inv("--evaluate", "e"),
        inv("--evaluate", "f"),
        inv("--evaluate", "g"),
    )

    add(
        "directory-functions",
        "expressions",
        {
            "justfile": """
a := home_directory()
b := cache_directory()
c := config_directory()
d := data_directory()
f := config_local_directory()
g := data_local_directory()
h := executable_directory()
default:
  @echo '{{a}}'
  @echo '{{b}}'
  @echo '{{c}}'
  @echo '{{d}}'
  @echo '{{f}}'
  @echo '{{g}}'
  @echo '{{h}}'
""",
        },
        inv(),
        inv(env={"XDG_CACHE_HOME": "relative-cache"}),
        inv("--evaluate", env={"XDG_CACHE_HOME": "relative-cache"}),
    )

    add(
        "directory-function-state-unsupported",
        "expressions",
        "e := state_directory()\ndefault:\n  @echo {{e}}\n",
        inv(),
        inv("--evaluate"),
    )

    add(
        "semver-matches",
        "expressions",
        """
a := semver_matches('1.2.3', '>=1.0.0')
b := semver_matches('1.2.3', '^1.2')
c := semver_matches('2.0.0', '^1.2')
d := semver_matches('0.2.5', '^0.2.3')
e := semver_matches('0.3.0', '^0.2.3')
f := semver_matches('1.3.0', '~1.2.3')
g := semver_matches('1.2.9', '~1.2.3')
h := semver_matches('1.2.3', '1.2.*')
i := semver_matches('1.3.0', '1.2.*')
j := semver_matches('1.2.3', '>=1.2.0, <2.0.0')
k := semver_matches('1.2.3', '*')
l := semver_matches('1.2.3', '=1.2.3')
m := semver_matches('1.2.3-alpha', '>=1.0.0')
n := semver_matches('1.2.3+build', '=1.2.3')
default:
  @echo {{a}} {{b}} {{c}} {{d}} {{e}} {{f}} {{g}} {{h}}
  @echo {{i}} {{j}} {{k}} {{l}} {{m}} {{n}}
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "path-join-empty",
        "expressions",
        """
a := join('/x', '')
b := join('x', '')
c := join('x/', '')
d := join('', 'x')
e := join('x', '', 'y')
f := join('x', '/y')
g := join('x', 'y/')
default:
  @echo '{{a}}|{{b}}|{{c}}|{{d}}|{{e}}|{{f}}|{{g}}'
""",
        inv(),
        inv("--evaluate"),
    )

    add(
        "semver-empty-requirement",
        "expressions",
        "p := semver_matches('1.2.3', '')\ndefault:\n  @echo {{p}}\n",
        inv(),
        inv("--evaluate"),
    )

    add(
        "semver-invalid-version",
        "expressions",
        "x := semver_matches('1.2', '>=1.0.0')\ndefault:\n  @echo {{x}}\n",
        inv(),
    )

    add(
        "semver-invalid-requirement",
        "expressions",
        "x := semver_matches('1.2.3', 'not-a-ver')\ndefault:\n  @echo {{x}}\n",
        inv(),
    )

    add(
        "shell-function",
        "expressions",
        """
a := shell('printf hi')
b := shell('sh', '-c', 'printf out; printf err >&2')
c := shell('printf %s\\\\n one two')
default:
  @echo '{{a}}|{{b}}|{{c}}'
""",
        inv(),
        inv("--evaluate"),
        inv("--dry-run"),
    )

    add(
        "shell-function-failure",
        "expressions",
        "x := shell('exit 3')\ndefault:\n  @echo {{x}}\n",
        inv(),
        inv("--dry-run"),
    )

    add(
        "backticks",
        "expressions",
        """
a := `printf hi`
b := `printf 'a\\nb\\n'`
c := `printf %s "$EXPORTED"`
export EXPORTED := 'env-value'
default:
  @echo '{{a}}|{{b}}|{{c}}'
""",
        inv(),
        inv("--evaluate"),
        inv("--dry-run"),
    )

    add(
        "backtick-failure",
        "expressions",
        "x := `exit 3`\ndefault:\n  @echo {{x}}\n",
        inv(),
        inv("--dry-run"),
    )

    add(
        "user-functions",
        "expressions",
        """
double(x) := x + x
greet(name, punct) := 'hi ' + name + punct
compose(x) := double(x) + greet(x, '!')
default:
  @echo {{double('ab')}}
  @echo {{greet('bob', '?')}}
  @echo {{greet('ann', '?')}}
  @echo {{compose('z')}}
""",
        inv(),
        inv("--unstable"),
        inv("--unstable", "--evaluate"),
        inv("--unstable", "--dump"),
    )

    add(
        "user-function-errors",
        "expressions",
        "foo(x) := x\nbar() := foo('a', 'b')\ndefault:\n  @echo {{bar()}}\n",
        inv("--unstable"),
        inv("--unstable", "default"),
    )

    # ------------------------------------------------------------------
    # recipes: parameters, dependencies, bodies, attributes, guards
    # ------------------------------------------------------------------
    add(
        "parameters",
        "recipes",
        """
@welcome name='world':
  echo hello {{name}}

@all a b='B' c=a:
  echo {{a}} {{b}} {{c}}

@star *args:
  @echo star={{quote(args)}}

@plus +args:
  @echo plus={{quote(args)}}

@exported $A='default' B='bee':
  @echo "$A-$B-{{A}}-{{B}}"
""",
        inv("welcome"),
        inv("welcome", "bob"),
        inv("welcome", "a", "b"),
        inv("all", "x"),
        inv("all", "x", "y"),
        inv("all", "x", "y", "z"),
        inv("all"),
        inv("star"),
        inv("star", "a", "b c"),
        inv("plus"),
        inv("plus", "a", "b"),
        inv("exported"),
        inv("exported", "override"),
        inv("--show", "welcome"),
        inv("--usage", "welcome"),
        inv("--usage", "all"),
        inv("--usage", "star"),
        inv("--usage", "exported"),
        inv("--dump"),
    )

    add(
        "recipe-names-and-paths",
        "recipes",
        """
@foo-bar_baz:
  @echo dashed
@other_recipe:
  @echo other
""",
        inv("foo-bar_baz"),
        inv("other_recipe"),
        inv("foo"),
        inv("--show", "foo-bar_baz"),
        inv("--show", "other_recipe"),
        inv("--list"),
    )

    add(
        "multiple-recipes-command-line",
        "recipes",
        """
@foo:
  @echo foo
@bar:
  @echo bar
@param x='d':
  @echo param={{x}}
""",
        inv("foo", "bar"),
        inv("param", "arg"),
        inv("param", "arg", "bar"),
        inv("foo", "--dry-run"),
        inv("foo", "x=1"),
    )

    add(
        "dependencies",
        "recipes",
        """
@a: b c
  @echo a
@b:
  @echo b
@c: b
  @echo c
@params x y: (echo-args x y)
  @echo params
@echo-args p q:
  @echo args={{p}},{{q}}
@expr-dep: (echo-args ('A' + 'B') 'C' / 'D')
  @echo done
@fail-dep: fails
  @echo never
@fails:
  @exit 4
@post: pre && post1 post2
  @echo post-body
@pre:
  @echo pre-body
@post1:
  @echo post1
@post2:
  @echo post2
""",
        inv("a"),
        inv("c"),
        inv("params", "1", "2"),
        inv("expr-dep"),
        inv("fail-dep"),
        inv("--no-deps", "a"),
        inv("post"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
    )

    add(
        "circular-dependencies",
        "recipes",
        """
a: b
b: c
c: a
""",
        inv("a"),
        inv("--dump"),
    )

    add(
        "self-dependency",
        "recipes",
        "foo: foo\n",
        inv("foo"),
    )

    add(
        "line-continuations",
        "recipes",
        """
@long a='x' b='y':
  @echo start \\
    middle \\
    end {{a}} {{b}}

@deps: \\
    a \\
    b
  @echo deps

@a:
  @echo A
@b:
  @echo B

@paren:
  @echo {{
    'a'
  + 'b'
  }}
""",
        inv("long"),
        inv("long", "1", "2"),
        inv("deps"),
        inv("paren"),
        inv("--dump"),
        inv("--fmt"),
        inv("--fmt", "--check"),
    )

    add(
        "shebang-recipes",
        "recipes",
        """
@direct arg:
  #!/bin/sh
  echo "arg={{arg}}"
  echo "base=${0##*/}"
  test -x "$0" && echo executable

@fail:
  #!/bin/sh
  echo before
  exit 5

@env-shebang:
  #!/usr/bin/env sh
  echo env-shebang
""",
        inv("direct", "val"),
        inv("fail"),
        inv("env-shebang"),
        inv("--dry-run", "direct", "val"),
        inv("--list"),
        inv("--dump"),
        inv("--show", "direct"),
        inv("--fmt"),
        inv("--fmt", "--check"),
    )

    add(
        "script-recipes",
        "recipes",
        """
[script('sh')]
@one:
  echo script-one

[script('sh', '-eu')]
@two x:
  echo "script-two={{x}}"

set script-interpreter := ['sh', '-e']

@three:
  echo script-three
""",
        inv("one"),
        inv("two", "hello"),
        inv("two"),
        inv("three"),
        inv("--dry-run", "one"),
        inv("--show", "one"),
        inv("--dump"),
        inv("--fmt"),
    )

    add(
        "script-recipe-conflict",
        "recipes",
        "[script]\nfoo:\n  echo hi\n",
        inv("foo"),
    )

    add(
        "quiet-infallible-guards",
        "recipes",
        """
set guards

@q:
  @echo quiet-line
  echo loud-line

@infail:
  -@exit 3
  @echo after-fail

@guarded ok:
  ?[[ '{{ok}}' == 'yes' ]]
  @echo proceeded

@badguard:
  ?exit 2
  @echo never

@badguard1:
  ?exit 1
  @echo after-one
""",
        inv("q"),
        inv("--quiet", "q"),
        inv("infail"),
        inv("guarded", "yes"),
        inv("guarded", "no"),
        inv("badguard"),
        inv("badguard1"),
        inv("--dump"),
        inv("--fmt"),
    )

    add(
        "guard-without-setting",
        "recipes",
        "@foo:\n  ?() { echo bar; }; ?\n",
        inv("foo"),
    )

    add(
        "recipe-attributes",
        "recipes",
        {
            "sub/.keep": "",
            "justfile": """
[private]
@secret:
  @echo secret

[doc('Documented recipe')]
@documented:
  @echo documented

[group('alpha')]
@a1:
  @echo a1

[linux]
@lin:
  @echo linux

[unix]
@uni:
  @echo unix

[macos]
@mac:
  @echo macos

[windows]
@win:
  @echo windows

[no-cd]
[working-directory('sub')]
@wd:
  @pwd

[positional-arguments]
@pos a b='two':
  @echo "$1-$2-{{a}}-{{b}}"

[env('MY_VAR', 'attr-value')]
@envattr:
  @echo "$MY_VAR"

[no-exit-message]
@quietfail:
  @exit 9

[exit-message]
@noisyfail:
  @exit 9

[metadata('a', 'b')]
@meta:
  @echo meta
""",
        },
        inv("--list"),
        inv("--list", "--include-private"),
        inv("--list", "--groups"),
        inv("--summary"),
        inv("--groups"),
        inv("--show", "secret"),
        inv("--show", "documented"),
        inv("--show", "wd"),
        inv("--show", "poss"),
        inv("secret"),
        inv("documented"),
        inv("lin"),
        inv("uni"),
        inv("mac"),
        inv("win"),
        inv("wd"),
        inv("pos", "one"),
        inv("pos", "one", "two"),
        inv("envattr"),
        inv("quietfail"),
        inv("noisyfail"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
        inv("--fmt"),
    )

    add(
        "attributes-doc-order",
        "recipes",
        """
# doc before attributes
[group('g')]
@ok:
  @echo ok
""",
        inv("--list"),
        inv("--show", "ok"),
        inv("--dump"),
        inv("ok"),
    )

    add(
        "attributes-before-doc-comment",
        "recipes",
        """
[group('g')]
[no-exit-message]
# doc after attributes
@bad:
  @echo bad
""",
        inv("--list"),
        inv("--dump"),
        inv("bad"),
    )

    add(
        "recipe-attributes-options",
        "recipes",
        """
set unstable
set lists

[arg('foo', long='foo', short='f', help='foo help', pattern='[a-z]+')]
[arg('bar', long='bar', flag, help='a flag')]
[arg('baz', long, multiple, min='1', max='2')]
[arg('qux', short='q', value='QUX')]
[arg('rest', long='rest')]
@opts foo bar baz='default' qux='qdef' *rest:
  @echo foo={{foo}}
  @echo bar={{bar}}
  @echo baz={{show(baz)}}
  @echo qux={{qux}}
  @echo rest={{show(rest)}}
""",
        inv("opts", "--foo", "abc"),
        inv("opts", "--foo=abc"),
        inv("opts", "-f", "abc"),
        inv("opts", "--foo", "ABC"),
        inv("opts", "--foo", "abc", "--bar"),
        inv("opts", "--foo", "abc", "--bar", "--baz", "one"),
        inv("opts", "--foo", "abc", "--bar", "--baz", "one", "--baz", "two"),
        inv("opts", "--foo", "abc", "--bar", "--baz"),
        inv("opts", "--foo", "abc", "--unknown", "x"),
        inv("opts", "positional"),
        inv("opts"),
        inv("opts", "--help"),
        inv("opts", "-h"),
        inv("--usage", "opts"),
        inv("--show", "opts"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
        inv("--fmt"),
    )

    add(
        "recipe-arg-pattern-errors",
        "recipes",
        """
[arg('bar', pattern='BAR')]
foo bar:
""",
        inv("foo", "BAR"),
        inv("foo", "bar"),
        inv("foo"),
        inv("foo", "a", "b"),
    )

    add(
        "recipe-confirm",
        "recipes",
        """
[confirm]
@dangerous:
  @echo dangerous

[confirm('Really?')]
@dangerous2:
  @echo dangerous2
""",
        inv("dangerous", stdin=""),
        inv("dangerous", stdin="n\n"),
        inv("dangerous", stdin="y\n"),
        inv("dangerous2", stdin="y\n"),
        inv("--yes", "dangerous"),
        inv("--dry-run", "dangerous"),
        inv("--show", "dangerous"),
        inv("--list"),
        inv("--dump"),
    )

    add(
        "parallel-attribute",
        "recipes",
        """
[parallel]
@p: a b
  @echo p
@a:
  @sleep 0.02
@b:
  @sleep 0.01
""",
        inv("p"),
        inv("--dump"),
        inv("--dry-run", "p"),
        inv("--show", "p"),
    )

    add(
        "working-directory-setting",
        "recipes",
        {
            "sub/.keep": "",
            "justfile": """
set working-directory := 'sub'

@where:
  @pwd
  @echo {{invocation_directory()}}
""",
        },
        inv("where"),
        inv("where", cwd="sub"),
        inv("--evaluate"),
        inv("--dump"),
    )

    add(
        "no-cd-setting",
        "recipes",
        {
            "sub/justfile": """
set no-cd
@where:
  @pwd
""",
        },
        inv("where", cwd="sub"),
        inv("--evaluate", cwd="sub"),
    )

    add(
        "recipe-body-escaping",
        "recipes",
        r"""
@string arg:
  @printf '%s\n' '{{arg}}'
  @printf '%s\n' "{{arg}}"
  @echo '{{{{literal-braces}}}}'
  @echo {{ "a\\tb" }}
  @echo {{ 'single' + "double" }}
""",
        inv("string", "it's a \"test\""),
        inv("string", "back\\slash"),
        inv("string", "$HOME `date` ; echo injected"),
        inv("--dry-run", "string", "x"),
        inv("--show", "string"),
        inv("--fmt"),
    )

    add(
        "recipe-errors",
        "recipes",
        """
@a:
  @exit 1
@b:
  -@exit 1
  @echo b-continued
@c:
  @echo before
  @false
  @echo after
""",
        inv("a"),
        inv("b"),
        inv("c"),
        inv("--no-deps", "a"),
        inv("--quiet", "a"),
        inv("--verbose", "a"),
    )

    # ------------------------------------------------------------------
    # modules, imports, overrides, fallback
    # ------------------------------------------------------------------
    add(
        "modules-external",
        "modules",
        {
            "justfile": """
mod foo
mod custom 'custom/bar.just'
mod? missing
mod? present

alias root_alias := foo::foo
""",
            "foo.just": """
x := 'FX'
mod child

[group('fg')]
@foo:
  @echo foo {{x}} {{module_path()}}

@rec a='z':
  @echo rec {{a}}

alias f := foo
""",
            "child.just": """
@c:
  @echo child {{module_path()}} {{module_directory()}}
""",
            "custom/bar.just": """
@hello:
  @echo bar-hello {{module_path()}}
""",
            "present.just": """
@p:
  @echo present
""",
        },
        inv("foo"),
        inv("foo", "foo"),
        inv("foo", "rec", "value"),
        inv("foo::foo"),
        inv("foo::rec", "value"),
        inv("root_alias"),
        inv("root_alias", "rec", "value"),
        inv("custom", "hello"),
        inv("custom::hello"),
        inv("foo", "child", "c"),
        inv("foo::child::c"),
        inv("foo", "f"),
        inv("missing"),
        inv("missing::x"),
        inv("present", "p"),
        inv("present::p"),
        inv("--list"),
        inv("--list", "--list-submodules"),
        inv("--list", "--unsorted"),
        inv("--summary"),
        inv("--summary", "--list-submodules"),
        inv("--groups"),
        inv("--show", "foo::foo"),
        inv("--show", "foo"),
        inv("--usage", "foo::foo"),
        inv("--usage", "foo", "foo"),
        inv("--usage", "foo::rec"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
        inv("--evaluate", "foo"),
    )

    add(
        "modules-inline",
        "modules",
        """
mod math::
  x := 'M'
  @add a b:
    @echo {{a + b}}
  mod nested::
    @deep:
      @echo {{module_path()}} {{x}}
    x := 'NESTED'

@root:
  @echo root
""",
        inv("--unstable", "math", "add", "1", "2"),
        inv("--unstable", "math::add", "1", "2"),
        inv("--unstable", "math", "nested", "deep"),
        inv("--unstable", "math::nested::deep"),
        inv("--unstable", "root"),
        inv("--unstable", "--list"),
        inv("--unstable", "--list", "--list-submodules"),
        inv("--unstable", "--dump"),
        inv("--unstable", "--dump", "--dump-format", "json"),
        inv("--unstable", "--usage", "math::add"),
        inv("--unstable", "--fmt"),
    )

    add(
        "modules-inline-nested-set-unstable",
        "modules",
        """
set unstable

mod math::
  @add a b:
    @echo {{a + b}}
  mod nested::
    @deep:
      @echo deep
""",
        inv("math", "add", "1", "2"),
        inv("math::nested::deep"),
        inv("--list", "--list-submodules"),
    )

    add(
        "modules-inline-top-level-set-unstable",
        "modules",
        """
set unstable

mod math::
  @add a b:
    @echo {{a + b}}
""",
        inv("math", "add", "1", "2"),
        inv("--list", "--list-submodules"),
        inv("--dump"),
    )

    add(
        "modules-inline-unstable",
        "modules",
        "mod foo::\n  bar:\n    @echo bar\n",
        inv(),
        inv("--unstable"),
        inv("--unstable", "foo", "bar"),
    )

    add(
        "modules-optional-disabled",
        "modules",
        """
mod? absent

a: absent::x
  @echo a

b:
  @echo b
""",
        inv("b"),
        inv("a"),
        inv("--list"),
        inv("--allow-missing", "a"),
        inv("--allow-missing", "--list"),
        inv("--dump"),
    )

    add(
        "modules-conditional-platform",
        "modules",
        """
set unstable

[unix]
mod platform::
  @run:
    @echo unix

[windows]
mod platform::
  @run:
    @echo windows
""",
        inv("platform", "run"),
        inv("--list", "--list-submodules"),
        inv("--dump"),
    )

    add(
        "modules-dir-search",
        "modules",
        {
            "justfile": "mod foo\n",
            "foo/mod.just": "mod bar\n@f:\n  @echo f\n",
            "foo/bar.just": "@b:\n  @echo b {{module_path()}}\n",
        },
        inv("foo", "f"),
        inv("foo::bar::b"),
        inv("--dump"),
    )

    add(
        "imports",
        "modules",
        {
            "justfile": """
import 'imports/common.just'
import? 'imports/missing.just'
import 'imports/vars.just'

@main:
  @echo main {{var}} {{upper('x')}}
""",
            "imports/common.just": """
import 'nested.just'

@helper:
  @echo imported-helper

alias h := helper
""",
            "imports/nested.just": """
@nested:
  @echo nested
""",
            "imports/vars.just": """
var := 'V'
""",
        },
        inv("main"),
        inv("helper"),
        inv("h"),
        inv("nested"),
        inv("--list"),
        inv("--list", "--unsorted"),
        inv("--summary"),
        inv("--show", "main"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
        inv("--fmt"),
    )

    add(
        "imports-user-function-summary",
        "modules",
        {
            "justfile": "import 'vars.just'\n@main:\n  @echo {{f('x')}}\n",
            "vars.just": "f(a) := a + '-f'\n",
        },
        inv("--summary"),
        inv("main"),
        inv("--unstable", "--summary"),
        inv("--unstable", "main"),
    )

    add(
        "imports-override-allowed",
        "modules",
        {
            "justfile": """
set allow-duplicate-recipes
set allow-duplicate-variables

f := 'root'
import 'base.just'

@helper:
  @echo root-helper

@main:
  @echo {{f}}
""",
            "base.just": """
f := 'base'

@helper:
  @echo base-helper
""",
        },
        inv("helper"),
        inv("main"),
        inv("--list"),
        inv("--evaluate"),
        inv("--dump"),
    )

    add(
        "imports-override-and-dup",
        "modules",
        {
            "justfile": """
import 'base.just'

@helper:
  @echo root-helper
""",
            "base.just": """
@helper:
  @echo base-helper
@only:
  @echo only
""",
        },
        inv("helper"),
        inv("only"),
        inv("--list"),
        inv("--dump"),
    )

    add(
        "imports-glob",
        "modules",
        {
            "justfile": """
set unstable
import glob 'conf/*.just'
import? glob 'optional/*.just'
""",
            "conf/a.just": "@a:\n  @echo A\n",
            "conf/b.just": "@b:\n  @echo B\n",
        },
        inv("a"),
        inv("b"),
        inv("--list"),
        inv("--list", "--unsorted"),
        inv("--dump"),
    )

    add(
        "imports-glob-unstable",
        "modules",
        {
            "justfile": "import glob 'conf/*.just'\n",
            "conf/a.just": "@a:\n  @echo A\n",
        },
        inv("a"),
        inv("--unstable", "a"),
        inv("--unstable", "--list"),
    )

    add(
        "imports-glob-missing",
        "modules",
        "set unstable\nimport glob 'conf/*.just'\ndefault:\n  @echo hi\n",
        inv("default"),
    )

    add(
        "import-missing-error",
        "modules",
        "import 'missing.just'\ndefault:\n  @echo hi\n",
        inv("default"),
        inv("--list"),
    )

    add(
        "overrides-cli",
        "modules",
        """
x := 'default'
y := x + '-y'
z := `exit 1`

@show a='A':
  @echo {{x}} {{y}} {{z}} {{a}}
""",
        inv("x=cli", "z=Z", "show"),
        inv("--set", "x", "cli", "--set", "z", "Z", "show"),
        inv("x=cli", "z=Z", "show", "arg"),
        inv("x=a=b", "z=Z", "show"),
        inv("unknown=1", "show"),
        inv("x=cli", "y=two", "z=Z", "show"),
        inv("0::x=bad", "show"),
        inv("--set", "0::x", "bad", "show"),
        inv("--set", "x", "show"),
        inv("--evaluate", "x=cli", "z=Z"),
        inv("--dump", "x=cli", "z=Z"),
    )

    add(
        "overrides-modules",
        "modules",
        {
            "justfile": "mod foo\n",
            "foo.just": """
x := 'a'
@show:
  @echo {{x}}
""",
        },
        inv("foo::x=cli", "foo::show"),
        inv("--set", "foo::x", "cli", "foo", "show"),
        inv("foo::x=cli", "foo"),
        inv("foo::nope=cli", "foo::show"),
        inv("foo::show", "foo::x=cli"),
    )

    add(
        "fallback-search",
        "modules",
        {
            "justfile": "root:\n  @echo root\n",
            "sub/justfile": "set fallback\nsub:\n  @echo sub\n",
            "sub/deep/.keep": "",
        },
        inv("root", cwd="sub"),
        inv("root", cwd="sub/deep"),
        inv("sub", cwd="sub"),
        inv("--list", cwd="sub"),
        inv("--verbose", "root", cwd="sub"),
        inv("--list", cwd="sub/deep"),
    )

    add(
        "global-fallback",
        "modules",
        {
            "justfile": "local:\n  @echo local\n",
            "global.just": "global:\n  @echo global\n",
        },
        inv("--global-fallback-justfile", "global.just", "global"),
        inv("--global-fallback-justfile", "global.just", "local"),
        inv("global", env={"JUST_GLOBAL_FALLBACK_JUSTFILE": "global.just"}),
        inv("--list", env={"JUST_GLOBAL_FALLBACK_JUSTFILE": "global.just"}),
        inv("--global-fallback-justfile", "missing.just", "global"),
    )

    # ------------------------------------------------------------------
    # dotenv
    # ------------------------------------------------------------------
    add(
        "dotenv-load",
        "dotenv",
        {
            "justfile": """
set dotenv-load

@show:
  @echo "$A|$B|$C"
  @echo "{{env('A')}}"
""",
            ".env": "A=1\nB=two words\nC='quoted'\n",
        },
        inv("show"),
        inv("--no-dotenv", "show"),
        inv("--dotenv-path", ".env", "show"),
        inv("--dotenv-filename", ".env", "show"),
        inv("--dump"),
    )

    add(
        "dotenv-not-loaded-by-default",
        "dotenv",
        {
            "justfile": "@show:\n  @echo \"${A:-unset}\"\n",
            ".env": "A=file\n",
        },
        inv("show"),
        inv("show", env={"A": "env"}),
        inv("--dotenv-filename", ".env", "show"),
        inv("--dotenv-path", ".env", "show"),
    )

    add(
        "dotenv-filename-path-required",
        "dotenv",
        {
            "justfile": """
set dotenv-filename := 'custom.env'
set dotenv-required

@show:
  @echo "$X"
""",
            "custom.env": "X=custom\n",
            "conf/other.env": "X=other\n",
        },
        inv("show"),
        inv("--no-dotenv", "show"),
        inv("--dotenv-filename", "other.env", "show"),
        inv("--dotenv-path", "conf/other.env", "show"),
        inv("--evaluate"),
    )

    add(
        "dotenv-required-missing",
        "dotenv",
        "set dotenv-required\n@show:\n  @echo hi\n",
        inv("show"),
        inv("--no-dotenv", "show"),
    )

    add(
        "dotenv-override",
        "dotenv",
        {
            "justfile": """
set dotenv-load
set dotenv-override

@show:
  @echo $KEY
""",
            ".env": "KEY=file\n",
        },
        inv("show", env={"KEY": "environment"}),
        inv("show"),
        inv("--no-dotenv", "show", env={"KEY": "environment"}),
    )

    add(
        "dotenv-no-override",
        "dotenv",
        {
            "justfile": """
set dotenv-load

@show:
  @echo $KEY
""",
            ".env": "KEY=file\n",
        },
        inv("show", env={"KEY": "environment"}),
        inv("show"),
    )

    add(
        "dotenv-command",
        "dotenv",
        {
            "justfile": r"""
set dotenv-command := 'printf "CMD_VAR=from-command\nOTHER=2\n"'

@show:
  @echo "$CMD_VAR|$OTHER"
""",
        },
        inv("show"),
        inv("--no-dotenv", "show"),
        inv("--dry-run", "show"),
        inv("--dotenv-command", "printf 'CMD_VAR=from-cli\\nOTHER=3\\n'", "show"),
        inv("--dump"),
    )

    add(
        "dotenv-attribute",
        "dotenv",
        {
            "justfile": """
[dotenv(path='.foo.env')]
@show:
  @echo $KEY
""",
            ".foo.env": "KEY=attribute\n",
            ".env": "KEY=wrong\n",
        },
        inv("show"),
        inv("--no-dotenv", "show"),
        inv("--dotenv-path", ".env", "show"),
        inv("--show", "show"),
        inv("--dump"),
    )

    add(
        "dotenv-attribute-missing",
        "dotenv",
        "[dotenv(path='.missing.env')]\n@show:\n  @echo hi\n",
        inv("show"),
    )

    add(
        "dotenv-parent-dir",
        "dotenv",
        {
            "justfile": "",
            ".env": "KEY=ROOT\n",
            "sub/justfile": "set dotenv-load\n@show:\n  @echo ${KEY:-unset}\n",
        },
        inv("show", cwd="sub"),
        inv("show", cwd="sub", env={"KEY": "env"}),
        inv("--dotenv-path", "../.env", "show", cwd="sub"),
    )

    # ------------------------------------------------------------------
    # settings
    # ------------------------------------------------------------------
    add(
        "setting-export-unexport",
        "settings",
        """
export A := 'a'
B := 'b'
unexport B

@show $P='param':
  @echo "(${A:-unset}|${B:-unset}|$U|$P|{{A}}|{{B}}|{{P}})"
""",
        inv("show", env={"B": "from-env", "U": "unrelated"}),
        inv("show", "arg", env={"B": "from-env", "U": "unrelated"}),
        inv("--dump"),
    )

    add(
        "setting-unexport-environment",
        "settings",
        """
unexport JUST_TEST_VARIABLE

@show:
  @echo "${JUST_TEST_VARIABLE:-unset}"
""",
        inv("show", env={"JUST_TEST_VARIABLE": "from-env"}),
        inv("--command", "sh", "-c", 'printf %s "${JUST_TEST_VARIABLE:-unset}"', env={"JUST_TEST_VARIABLE": "from-env"}),
    )

    add(
        "setting-export-unexport-conflict",
        "settings",
        """
set export
C := 'c'
unexport C
@show:
  @echo "$C"
""",
        inv("show"),
        inv("--dump"),
    )

    add(
        "setting-unexport-only",
        "settings",
        """
unexport B
@show:
  @echo "(${B:-unset})|$A"
""",
        inv("show", env={"A": "a-env", "B": "b-env"}),
        inv("--command", "sh", "-c", "printf '%s|%s' \"${A:-unset}\" \"${B:-unset}\"", env={"A": "a-env", "B": "b-env"}),
    )

    add(
        "setting-positional-arguments",
        "settings",
        """
set positional-arguments

@foo a b='two' *rest:
  @echo "$1|$2|$3|$4"
  @echo "{{a}}|{{b}}|{{quote(rest)}}"
  @echo {{`printf "bt=%s" "$1"`}}
""",
        inv("foo", "one"),
        inv("foo", "one", "TWO"),
        inv("foo", "one", "TWO", "three", "four"),
        inv("--dump"),
    )

    add(
        "setting-indentation-spaces",
        "settings",
        {
            "justfile": "set indentation := '  '\n\nfoo:\n  echo a\n  if true; then\n    echo b\n  fi\n",
        },
        inv("foo"),
        inv("--fmt", "--check"),
        inv("--dump"),
    )

    add(
        "setting-indentation-tabs",
        "settings",
        {
            "justfile": "foo:\n\techo a\n\tif true; then\n\t\techo b\n\tfi\n",
        },
        inv("foo"),
        inv("--fmt", "--check"),
        inv("--fmt", "--indentation", "    "),
        inv("--dump"),
    )

    add(
        "setting-lazy",
        "settings",
        """
set lazy

unused := `exit 1`
used := 'ok'

@show:
  @echo {{used}}
""",
        inv("show"),
        inv("--evaluate"),
        inv("--dump"),
        inv("--evaluate", "used"),
    )

    add(
        "setting-lazy-used-failure",
        "settings",
        """
set lazy

x := `exit 1`

@show:
  @echo {{x}}
""",
        inv("show"),
        inv("--evaluate"),
    )

    add(
        "setting-allow-duplicate",
        "settings",
        """
set allow-duplicate-recipes
set allow-duplicate-variables

x := 'first'
x := 'second'

@foo:
  @echo one

@foo:
  @echo two
""",
        inv("--evaluate"),
        inv("--dump"),
        inv("--list"),
        inv("foo"),
    )

    add(
        "duplicate-recipe-error",
        "settings",
        "foo:\n  @echo one\nfoo:\n  @echo two\n",
        inv("foo"),
        inv("--list"),
    )

    add(
        "duplicate-variable-error",
        "settings",
        "x := 'one'\nx := 'two'\ndefault:\n  @echo {{x}}\n",
        inv("default"),
        inv("--evaluate"),
    )

    add(
        "setting-ignore-comments",
        "settings",
        """
set ignore-comments

foo:
  # {{ error('must not evaluate') }}
  echo something-useful
  # comment continuation \\
  echo after
""",
        inv("foo"),
        inv("--dump"),
    )

    add(
        "setting-ignore-comments-false",
        "settings",
        """
set ignore-comments := false

foo:
  # comment continuation \\
  echo after
""",
        inv("foo"),
        inv("--dry-run", "foo"),
    )

    add(
        "setting-default-list",
        "settings",
        """
set default-list

foo:
  @echo foo

bar:
  @echo bar
""",
        inv(),
        inv("foo"),
        inv("bar"),
        inv("--list"),
        inv("--dump"),
    )

    add(
        "setting-quiet-no-exit-message",
        "settings",
        """
set quiet
set no-exit-message

foo:
  echo hello

[no-quiet]
@loud:
  echo loud

fails:
  @exit 6
""",
        inv("foo"),
        inv("loud"),
        inv("fails"),
        inv("--quiet", "loud"),
        inv("--verbose", "foo"),
        inv("--dump"),
    )

    add(
        "setting-shell",
        "settings",
        """
set shell := ['sh', '-eu', '-c']

x := `printf from-backtick`

@foo:
  echo "$0|$1"
  echo "{{x}}"
""",
        inv("foo", "arg"),
        inv("--shell", "sh", "--shell-arg", "-c", "foo", "arg"),
        inv("--shell", "sh", "--shell-arg", "-c", "--clear-shell-args", "foo", "arg"),
        inv("--shell", "sh", "--shell-arg", "-eu", "--shell-arg", "-c", "foo", "arg"),
        inv("--shell", "nonexistent-shell-xyz", "foo"),
        inv("--dump"),
    )

    add(
        "setting-shell-clear-args",
        "settings",
        {
            "justfile": """
@foo:
  @echo "$0|$1|$2"
""",
        },
        inv("--shell", "sh", "--shell-arg", "-c", "--clear-shell-args", "foo", "one", "two"),
        inv("--shell", "sh", "--shell-arg", "-eu", "--shell-arg", "-c", "--clear-shell-args", "foo", "one", "two"),
        inv("--clear-shell-args", "foo", "one", "two"),
    )

    add(
        "setting-dry-run-all",
        "settings",
        """
set dry-run := 'all'

x := `echo backtick`

foo y=`echo default`:
  echo {{x}} {{y}}
  echo {{shell('echo fn')}}
""",
        inv("foo"),
        inv("--dry-run", "foo"),
        inv("foo", "arg"),
        inv("--dump"),
    )

    add(
        "setting-dry-run-recipes",
        "settings",
        """
set dry-run := 'recipes'

x := `echo backtick`

foo y=`echo default`:
  echo {{x}} {{y}}
  echo {{shell('echo fn')}}
""",
        inv("foo"),
        inv("--dry-run", "foo"),
    )

    add(
        "setting-dry-run-invalid",
        "settings",
        "set dry-run := 'nope'\nfoo:\n  @echo hi\n",
        inv("foo"),
    )

    add(
        "setting-minimum-version",
        "settings",
        "set minimum-version := '1.60.0'\nfoo:\n  @echo ok\n",
        inv("foo"),
        inv("--dump"),
    )

    add(
        "setting-minimum-version-too-new",
        "settings",
        "set minimum-version := '999.0.0'\nfoo:\n  @echo ok\n",
        inv("foo"),
    )

    add(
        "setting-conflicts",
        "settings",
        "set dotenv-command := 'true'\nset dotenv-path := '.env'\nfoo:\n",
        inv("foo"),
    )

    add(
        "setting-working-directory-and-no-cd-conflict",
        "settings",
        "set working-directory := '.'\nset no-cd\nfoo:\n",
        inv("foo"),
    )

    add(
        "setting-unknown",
        "settings",
        "set no-such-setting\nfoo:\n",
        inv("foo"),
    )

    # ------------------------------------------------------------------
    # format, dump, json, list, show, usage, summary, groups, completions
    # ------------------------------------------------------------------
    add(
        "format-basic",
        "cli",
        """x   :=    'a'   + 'b'
set   shell :=   ['sh','-cu']
#   comment   with   spaces

[group('g')]
@foo   a = 'x'   b='y'   *rest:
     echo {{x}}   {{ a }} {{b}} {{rest}}

alias   f   := foo
""",
        inv("--fmt"),
        inv("--fmt", "--check"),
        inv("--dump"),
        inv("foo"),
        inv("f"),
    )

    add(
        "format-check-diff",
        "cli",
        "x:=``\nfoo:\n  echo hi\n",
        inv("--fmt", "--check"),
        inv("--fmt", "--check", "--quiet"),
        inv("--fmt", "--check", "--color", "always"),
    )

    add(
        "format-stdin",
        "cli",
        {},
        inv("--fmt", "--justfile", "-", stdin="x:=``\n"),
        inv("--fmt", "--justfile", "-", stdin="x := ``\n"),
        inv("--fmt", "--check", "--justfile", "-", stdin="x:=``\n"),
        inv("--fmt", "--justfile", "-", stdin=""),
    )

    add(
        "format-files",
        "cli",
        {
            "a.just": "x   := 'a'",
            "b.just": "y:= 'b'\n",
            "bad.just": "x :=\n",
        },
        inv("--fmt-files", "a.just", "b.just"),
        inv("--fmt-files", "a.just", "b.just", "--check"),
        inv("--fmt-files", "bad.just", "--check"),
        inv("--fmt-files", "bad.just", "b.just", "--check"),
        inv("--fmt-files", "--check"),
        inv("--fmt-files", "a.just", "--set", "x", "y"),
    )

    add(
        "format-quiet-and-errors",
        "cli",
        "x := 'ok'\n",
        inv("--fmt", "--quiet"),
        inv("--fmt", "--check"),
        inv("--fmt", "--unstable"),
        inv("--fmt", "extra"),
        inv("--formatted"),
    )

    add(
        "format-color-and-modules",
        "cli",
        {
            "justfile": "mod foo\nx:='a'\n",
            "foo.just": "y:= 'b'\n",
        },
        inv("--fmt", "--check"),
        inv("--fmt", "--check", "--color", "always"),
        inv("--fmt"),
        inv("--dump"),
    )

    add(
        "dump-json-complex",
        "cli",
        {
            "justfile": """
# root doc comment
set unstable
set lists
set export
foo := 'bar'
export baz := foo + '-baz'
alias f := recipe

[group('grp')]
[doc('Recipe doc')]
[arg('a-param', long='alpha', help='alpha help')]
@recipe a-param='default' b='two' *rest: dep && post
  # body comment
  @echo {{a-param}} {{b}} {{rest}}

@dep:
  @echo dep

@post:
  @echo post

mod sub
""",
            "sub.just": "@inner x='y':\n  @echo {{x}}\n",
        },
        inv("--dump"),
        inv("--json"),
        inv("--dump", "--dump-format", "just"),
        inv("--dump", "--dump-format", "json"),
        inv("--dump", "--dump-format", "bad"),
        inv("--dump", "--color", "always"),
    )

    add(
        "list-aliases-and-groups",
        "cli",
        """
# doc for alpha
[group('one')]
@alpha:
  @echo alpha

[group('one')]
[group('two')]
@beta:
  @echo beta

[private]
@hidden:
  @echo hidden

[doc('doc for gamma')]
@gamma:
  @echo gamma

alias a := alpha
alias b := beta
alias h := hidden
""",
        inv("--list"),
        inv("--list", "--unsorted"),
        inv("--list", "--include-private"),
        inv("--list", "--no-aliases"),
        inv("--list", "--alias-style", "left"),
        inv("--list", "--alias-style", "right"),
        inv("--list", "--alias-style", "separate"),
        inv("--list", "--alias-style", "bad"),
        inv("--list", "--group", "one"),
        inv("--list", "--group", "one", "--group", "two"),
        inv("--list", "--group", "missing"),
        inv("--groups"),
        inv("--groups", "--unsorted"),
        inv("--summary"),
        inv("--summary", "--unsorted"),
        inv("--list", "--list-heading", ""),
        inv("--list", "--list-prefix", "  -> "),
    )

    add(
        "list-alias-signature-and-doc-alignment",
        "cli",
        """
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
""",
        inv("--list"),
        inv("--list", "--alias-style", "left"),
        inv("--list", "--alias-style", "separate"),
        inv("--list", "--group", "g"),
        inv("--list", "--include-private"),
        inv("--show", "t"),
    )

    add(
        "format-attribute-order",
        "cli",
        """
[group('g')]
[doc('Recipe doc')]
[private]
[no-exit-message]
@foo:
  @echo hi
""",
        inv("--dump"),
        inv("--show", "foo"),
        inv("--fmt", "--check"),
        inv("--fmt"),
        inv("--dump"),
    )

    add(
        "json-module-alias",
        "cli",
        {
            "justfile": "mod m\nalias r := m::inner\n",
            "m.just": "@inner x='y':\n  @echo {{x}}\n",
        },
        inv("--dump", "--dump-format", "json"),
        inv("--json"),
        inv("--dump"),
        inv("--list"),
        inv("r"),
    )

    add(
        "evaluate-formats",
        "cli",
        """
foo := 'a'
hello := 'b\\t'
export exported := 'x y'
foo-bar := 'dash'
_private := 'secret'
@show:
  @echo {{foo}}
""",
        inv("--evaluate"),
        inv("--evaluate", "foo"),
        inv("--evaluate", "exported"),
        inv("--evaluate", "--evaluate-format", "shell"),
        inv("--evaluate", "--evaluate-format", "shell"),
        inv("--evaluate", "--evaluate-format", "just"),
        inv("--variables"),
        inv("--variables", "--unsorted"),
        inv("--dump", "--dump-format", "just"),
    )

    add(
        "dotenv-parsing",
        "dotenv",
        {
            "justfile": """
set dotenv-load

@show:
  @echo "{{env('PLAIN', 'unset')}}|{{env('EXPORTED', 'unset')}}|{{env('QUOTED', 'unset')}}|{{env('SPACED', 'unset')}}|{{env('COMMENTED', 'unset')}}"
""",
            ".env": """# comment line
PLAIN=value
export EXPORTED=exported-value
QUOTED="quoted value"
SPACED= spaced value
COMMENTED=foo # trailing
EMPTY=
""",
        },
        inv("show"),
        inv("--dump"),
    )

    add(
        "timestamp-flag",
        "cli",
        "foo:\n  @echo hi\n  @echo there\n",
        inv("--timestamp", "--timestamp-format", "%Y-%m-%dT%H:%M:%S", "foo", norm=("timestamp",)),
        inv("--timestamp", "foo", norm=("timestamp",)),
    )

    add(
        "json-and-ast",
        "cli",
        """
set unstable
set lists
x := 'a' && 'b'
y := 'a' || 'b'
default:
  @echo {{x}} {{y}}
""",
        inv("--unstable", "--dump", "--dump-format", "json"),
        inv("--unstable", "--dump"),
        inv("--unstable"),
    )

    add(
        "show-variants",
        "cli",
        {
            "justfile": """
# doc
[group('g')]
[no-exit-message]
@recipe a='one' b='two':
  echo {{a}} {{b}}

alias r := recipe

mod m
""",
            "m.just": """
@inner x:
  @echo {{x}}
""",
        },
        inv("--show", "recipe"),
        inv("--show", "r"),
        inv("--show", "m::inner"),
        inv("--show", "m"),
        inv("--show"),
        inv("--show", "missing"),
        inv("--show", "rec"),
    )

    add(
        "usage-variants",
        "cli",
        {
            "justfile": """
set unstable
set lists

[arg('a', short='a', help='alpha help')]
[arg('b', pattern='[0-9]+', help='bee')]
[arg('c', long='cee', value='CEE')]
@cmd a b c='three' *rest:
  @echo {{a}} {{b}} {{c}} {{rest}}

@simple x y='default':
  @echo simple

mod m
""",
            "m.just": "@run flag='x':\n  @echo run\n",
        },
        inv("--usage", "cmd"),
        inv("--usage", "simple"),
        inv("--usage", "m::run"),
        inv("--usage"),
        inv("--usage", "missing"),
        inv("--usage", "cmd", "extra"),
    )

    add(
        "completions",
        "cli",
        "foo:\n  @echo foo\n\nbar:\n  @echo bar\n",
        inv("--completions", "bash"),
        inv("--completions", "zsh"),
        inv("--completions", "fish"),
        inv("--completions", "elvish"),
        inv("--completions", "powershell"),
        inv("--completions", "nushell"),
        inv("--completions", "bad"),
        inv("--completions", "bash", "extra"),
        inv("--", "just", "", env={"JUST_COMPLETE": "fish"}),
        inv("--", "just", "f", env={"JUST_COMPLETE": "fish"}),
        inv("--", "just", "", env={"JUST_COMPLETE": "bash"}),
        inv("--", "just", "--list", "", env={"JUST_COMPLETE": "zsh"}),
        inv("--", "just", "", env={"JUST_COMPLETE": "bad"}),
    )

    add(
        "man-changelog",
        "cli",
        "foo:\n  @echo foo\n",
        inv("--man"),
        inv("--changelog"),
    )

    add(
        "init-command",
        "cli",
        {"sub/.keep": ""},
        inv("--init", cwd="sub"),
        inv("--list", cwd="sub"),
        inv("--dump", cwd="sub"),
        inv("--init", cwd="sub"),
    )

    add(
        "choose-command",
        "cli",
        """
foo:
  @echo foo

_bar:
  @echo bar

baz:
  @echo baz

needs-arg arg:
  @echo {{arg}}
""",
        inv("--choose", env={"JUST_CHOOSER": "head -n1"}),
        inv("--chooser", "head -n1", "--choose"),
        inv("--choose", "--chooser", "tail -n1", "--list"),
    )

    add(
        "edit-command",
        "cli",
        "foo:\n  @echo foo\n",
        inv("--edit", env={"EDITOR": "echo"}),
        inv("--edit", env={"VISUAL": "echo", "EDITOR": "false"}),
        inv("--edit", env={"EDITOR": "false"}),
    )

    add(
        "command-flag",
        "cli",
        {
            "justfile": """
set dotenv-load
export FOO := 'exported'
bar := 'not-exported'

@foo:
  @echo $FOO
""",
            ".env": "DOTENV_VAR=from-dotenv\n",
        },
        inv("--command", "sh", "-c", "echo \"$FOO|$DOTENV_VAR|${bar:-unset}\""),
        inv("--command", "sh", "-c", "exit 3"),
        inv("--command"),
        inv("--shell-command", "echo hi"),
    )

    add(
        "search-directory-arguments",
        "cli",
        {
            "justfile": "root-recipe:\n  @echo root\n",
            "child/justfile": "child-recipe:\n  @echo child\n",
        },
        inv("--list", "..", cwd="child"),
        inv("--summary", "..", cwd="child"),
        inv("--list", ".", cwd="child"),
        inv("--list", "missing-dir", cwd="child"),
        inv("--show", "../root-recipe", cwd="child"),
        inv("--usage", "../root-recipe", cwd="child"),
    )

    # ------------------------------------------------------------------
    # parser / semantic error paths
    # ------------------------------------------------------------------
    add(
        "error-undefined-variable",
        "errors",
        "x := y\ndefault:\n  @echo {{x}}\n",
        inv(),
        inv("--evaluate"),
        inv("--color", "always"),
    )

    add(
        "error-unknown-function",
        "errors",
        "x := no_such_function('a')\ndefault:\n  @echo {{x}}\n",
        inv(),
    )

    add(
        "error-function-arity",
        "errors",
        "x := replace('a')\ndefault:\n  @echo {{x}}\n",
        inv(),
        inv("--evaluate"),
    )

    add(
        "error-function-invalid-value",
        "errors",
        "x := uppercase(['a', 'b'])\ndefault:\n  @echo {{x}}\n",
        inv(),
    )

    add(
        "error-missing-colon",
        "errors",
        "foo\n  echo hi\n",
        inv("foo"),
    )

    add(
        "error-bad-indentation",
        "errors",
        "foo:\n  echo a\n echo b\n",
        inv("foo"),
    )

    add(
        "error-mixed-indentation",
        "errors",
        "foo:\n\techo a\n  echo b\n",
        inv("foo"),
    )

    add(
        "error-unterminated-string",
        "errors",
        "x := 'abc\ndefault:\n  echo hi\n",
        inv(),
    )

    add(
        "error-invalid-escape",
        "errors",
        'x := "\\q"\ndefault:\n  echo hi\n',
        inv(),
    )

    add(
        "error-unexpected-token",
        "errors",
        "x := @\ndefault:\n  echo hi\n",
        inv(),
    )

    add(
        "error-duplicate-parameter",
        "errors",
        "foo a a:\n  @echo {{a}}\n",
        inv("foo", "1", "2"),
    )

    add(
        "error-alias-unknown-target",
        "errors",
        "alias a := missing\nfoo:\n  @echo foo\n",
        inv("--list"),
        inv("a"),
    )

    add(
        "error-unknown-attribute",
        "errors",
        "[no-such-attribute]\nfoo:\n",
        inv("foo"),
    )

    add(
        "error-duplicate-attribute",
        "errors",
        "[linux]\n[linux]\nfoo:\n  @echo foo\n",
        inv("foo"),
    )

    add(
        "error-invalid-attribute-arg",
        "errors",
        "[private('x')]\nfoo:\n",
        inv("foo"),
    )

    add(
        "error-invalid-recipe-name",
        "errors",
        "foo:::\n  @echo hi\n",
        inv(),
    )

    add(
        "error-parameter-default-uses-later",
        "errors",
        "@foo a b=c c='x':\n  @echo {{b}}\n",
        inv("foo", "1"),
    )

    add(
        "error-module-missing",
        "errors",
        "mod absent\nfoo:\n  @echo foo\n",
        inv("foo"),
        inv("--list"),
    )

    add(
        "error-module-path-syntax",
        "errors",
        "mod foo\n",
        inv(":foo::foo"),
        inv("foo::"),
        inv("foo::missing"),
    )

    add(
        "error-recursion",
        "errors",
        "x := `exit 20`\nfoo:\n  @echo {{x}}\n",
        inv("foo"),
        inv("--evaluate"),
    )

    add(
        "cli-error-unknown-option",
        "errors",
        "foo:\n  @echo foo\n",
        inv("--definitely-unknown"),
        inv("-Z"),
        inv("--list", "--dump"),
        inv("--justfile"),
        inv("--dump-format", "bogus", "--dump"),
        inv("--evaluate-format", "bogus", "--evaluate"),
        inv("--color", "bogus", "foo"),
        inv("--alias-style", "bogus", "--list"),
        inv("--check"),
    )

    add(
        "cli-error-conflicting-commands",
        "errors",
        "foo:\n  @echo foo\n",
        inv("--summary", "--list"),
        inv("--list", "--show", "foo"),
        inv("--evaluate", "--dump"),
        inv("--dry-run", "--evaluate"),
        inv("--dump-format", "json"),
        inv("--group", "g", "foo"),
    )

    add(
        "cli-env-defaults",
        "errors",
        "foo:\n  @echo foo\n",
        inv(env={"JUST_COLOR": "always", "JUST_QUIET": "1"}),
        inv(env={"JUST_UNSTABLE": "1", "JUST_DRY_RUN": "1"}),
        inv("--list", env={"JUST_LIST_HEADING": "Recipes!", "JUST_LIST_PREFIX": "* "}),
        inv("--list", env={"JUST_JUSTFILE_NAME": "custom.just"}),
        inv("--dump", env={"JUST_DUMP_FORMAT": "json"}),
        inv("--evaluate", env={"JUST_EVALUATE_FORMAT": "shell"}),
        inv("missing", env={"JUST_ALLOW_MISSING": "1"}),
    )

    return cases


# ----------------------------------------------------------------------
# deterministic randomized valid justfile corpus
# ----------------------------------------------------------------------
SAFE_STRINGS = [
    "",
    "a",
    "z",
    "foo",
    "bar",
    "foo bar",
    "  padded  ",
    "A-B_c",
    "one.two",
    "path/to/file.txt",
    "x/y",
    "café",
    "123",
    "0",
    "true",
    "false",
    "fooBar_baz-qux",
    "UP lower",
    "a,b,c",
    "a b  c",
    "~tilde",
    "a//b/./c/../d",
]
COOKED_STRINGS = [
    '"a\\tb"',
    '"line1\\nline2"',
    '"quote\\"inside"',
    '"back\\\\slash"',
    '"\\u{41}BC"',
]
REGEX_PATTERNS = [
    "^a",
    "b$",
    "[0-9]+",
    "[a-z]+",
    "foo|bar",
    "a.c",
    "^[A-Za-z_]+$",
    "[0-9]{2}",
    r"\d+",
    r"\w+",
    "(?i)foo",
    "a*",
    "a+b?",
]
SEMVER_VERSIONS = ["0.1.0", "0.2.5", "0.3.0", "1.0.0", "1.2.3", "1.2.9", "1.3.0", "2.0.0"]
SEMVER_REQS = [
    ">=0.1.0",
    ">=1.0.0",
    "<2.0.0",
    "^1.2",
    "^0.2.3",
    "~1.2.3",
    "1.2.*",
    "=1.2.3",
    ">=1.2.0, <2.0.0",
    "*",
]
UNARY_STR_FUNCS = [
    "trim",
    "trim_start",
    "trim_end",
    "lowercase",
    "uppercase",
    "capitalize",
    "snakecase",
    "kebabcase",
    "shoutysnakecase",
    "shoutykebabcase",
    "lowercamelcase",
    "uppercamelcase",
    "titlecase",
    "encode_uri_component",
    "clean",
    "sha256",
    "blake3",
]


def lit(value: str) -> str:
    # SAFE_STRINGS contains no single quotes or newlines.
    return "'" + value + "'"


def gen_str_atom(rng: random.Random, str_vars: list[str]) -> str:
    roll = rng.random()
    if str_vars and roll < 0.30:
        return rng.choice(str_vars)
    if roll < 0.72:
        return lit(rng.choice(SAFE_STRINGS))
    if roll < 0.86:
        return rng.choice(COOKED_STRINGS)
    return rng.choice(["HEX", "HEXUPPER", "PATH_SEP", "PATH_VAR_SEP"])


def gen_regex(rng: random.Random) -> str:
    return lit(rng.choice(REGEX_PATTERNS))


def gen_cond(rng: random.Random, str_vars: list[str], depth: int) -> str:
    # Without `set lists`, an `if` condition must be a direct (unparenthesized)
    # comparison. Keep generated conditions in that form to stay valid.
    lhs = gen_str(rng, str_vars, max(0, depth - 1))
    op = rng.choice(["==", "!=", "=~", "!~"])
    if op in ("=~", "!~"):
        rhs = gen_regex(rng)
    else:
        rhs = gen_str(rng, str_vars, max(0, depth - 1))
    return f"{lhs} {op} {rhs}"

def gen_str(rng: random.Random, str_vars: list[str], depth: int) -> str:
    if depth <= 0 or rng.random() < 0.33:
        return gen_str_atom(rng, str_vars)
    roll = rng.random()
    if roll < 0.16:
        return f"({gen_str(rng, str_vars, depth - 1)} + {gen_str(rng, str_vars, depth - 1)})"
    if roll < 0.28:
        return f"({gen_str(rng, str_vars, depth - 1)} / {gen_str(rng, str_vars, depth - 1)})"
    if roll < 0.48:
        cond = gen_cond(rng, str_vars, max(0, depth - 2))
        then = gen_str(rng, str_vars, depth - 1)
        other = gen_str(rng, str_vars, depth - 1)
        return f"(if {cond} {{ {then} }} else {{ {other} }})"
    if roll < 0.72:
        fn = rng.choice(UNARY_STR_FUNCS)
        return f"{fn}({gen_str(rng, str_vars, depth - 1)})"
    if roll < 0.82:
        args = ", ".join(
            [gen_str(rng, str_vars, depth - 1), lit(rng.choice(["a", "-", " ", "foo"])), lit(rng.choice(["X", "", "yy"]))]
        )
        return f"replace({args})"
    if roll < 0.88:
        args = ", ".join(
            [gen_str(rng, str_vars, depth - 1), gen_regex(rng), lit(rng.choice(["X", "", "<match>"]))]
        )
        return f"replace_regex({args})"
    if roll < 0.93:
        fn = rng.choice(["append", "prepend"])
        return f"{fn}({lit(rng.choice(['.c', 'pre-', '!']))}, {gen_str(rng, str_vars, depth - 1)})"
    if roll < 0.97:
        ver = lit(rng.choice(SEMVER_VERSIONS))
        req = lit(rng.choice(SEMVER_REQS))
        return f"semver_matches({ver}, {req})"
    return f"join({gen_str(rng, str_vars, depth - 1)}, {gen_str(rng, str_vars, depth - 1)})"


def gen_list(rng: random.Random, list_vars: list[str], str_vars: list[str], depth: int) -> str:
    if depth <= 0:
        options = ["[]", "[" + gen_str(rng, str_vars, 0) + "]"]
        if list_vars:
            options.append(rng.choice(list_vars))
        return rng.choice(options)
    roll = rng.random()
    if roll < 0.12:
        return "[]"
    if roll < 0.34:
        elements = [gen_str(rng, str_vars, depth - 1) for _ in range(rng.randint(1, 3))]
        return "[" + ", ".join(elements) + "]"
    if roll < 0.44 and list_vars:
        return rng.choice(list_vars)
    if roll < 0.56:
        return f"quote({gen_str(rng, str_vars, depth - 1)})"
    if roll < 0.72:
        sep = rng.choice([",", " ", "", "|"])
        return f"split({gen_str(rng, str_vars, depth - 1)}, {lit(sep)})"
    if roll < 0.84:
        fn = rng.choice(["append", "prepend"])
        return f"{fn}({lit(rng.choice(['.x', 'p-', '!']))}, {gen_list(rng, list_vars, str_vars, depth - 1)})"
    return f"({gen_list(rng, list_vars, str_vars, depth - 1)} ++ {gen_list(rng, list_vars, str_vars, depth - 1)})"


def gen_expr_case(rng: random.Random, index: int) -> Case:
    lines: list[str] = []
    if index % 5 == 4:
        n_lists = rng.randint(2, 4)
        n_strs = rng.randint(2, 4)
        list_vars: list[str] = []
        str_vars: list[str] = []
        for i in range(n_lists):
            name = f"l{i}"
            expr = gen_list(rng, list_vars, str_vars, 2)
            lines.append(f"{name} := {expr}")
            list_vars.append(name)
        for i in range(n_strs):
            name = f"s{i}"
            if list_vars and rng.random() < 0.5:
                choice = rng.randrange(4)
                lv = rng.choice(list_vars)
                if choice == 0:
                    expr = f"show({lv})"
                elif choice == 1:
                    expr = f"join_list({lv}, {lit(rng.choice([',', '-', ' ']))})"
                elif choice == 2:
                    expr = f"len({lv})"
                else:
                    other = gen_str(rng, str_vars, 2)
                    expr = f"({gen_str(rng, str_vars, 1)} + {other})"
            else:
                expr = gen_str(rng, str_vars, 2)
            lines.append(f"{name} := {expr}")
            str_vars.append(name)
        header = "set unstable\nset lists\n\n"
        display_lines = [f"  @echo '{{{{show({lv})}}}}'" for lv in list_vars]
        display_lines += [f"  @echo '{{{{{sv}}}}}'" for sv in str_vars]
        lines.append("@default:")
        lines.extend(display_lines)
        all_vars = str_vars
    else:
        n_vars = rng.randint(4, 8)
        str_vars: list[str] = []
        header = "\n"
        for i in range(n_vars):
            name = f"v{i}"
            expr = gen_str(rng, str_vars, 2)
            prefix = "export " if rng.random() < 0.1 else ""
            lines.append(f"{prefix}{name} := {expr}")
            str_vars.append(name)
        body = "|".join("{{" + v + "}}" for v in str_vars)
        lines.append(f"@default:\n  @echo '{body}'")
        all_vars = str_vars
    source = header + "\n".join(lines) + "\n"
    invocations = [
        inv("--evaluate", env={"DIFF_ENV": "envvalue"}),
        inv("--dump", env={"DIFF_ENV": "envvalue"}),
        inv("--dump", "--dump-format", "json", env={"DIFF_ENV": "envvalue"}),
        inv(env={"DIFF_ENV": "envvalue"}),
    ]
    if all_vars:
        invocations.append(inv("--evaluate", rng.choice(all_vars), env={"DIFF_ENV": "envvalue"}))
    if rng.random() < 0.5:
        invocations.append(inv("--fmt", "--check", env={"DIFF_ENV": "envvalue"}))
    return Case(
        name=f"expr-{index:04d}",
        group="random-expr",
        files={"justfile": source},
        invocations=invocations,
    )


def gen_recipe_case(rng: random.Random, index: int) -> Case:
    n_recipes = rng.randint(2, 4)
    recipe_names = ["default"] + [f"r{i}" for i in range(1, n_recipes)]
    infos: list[dict] = []
    lines: list[str] = []
    for pos, name in enumerate(recipe_names):
        params: list[dict] = []
        if pos > 0:
            n_params = rng.randint(0, 3)
            # Just requires required parameters, then defaults, then at most one
            # variadic parameter last.
            n_required = rng.randint(0, n_params)
            remaining = n_params - n_required
            has_variadic = remaining > 0 and rng.random() < 0.35
            n_defaults = remaining - (1 if has_variadic else 0)
            for pi in range(n_params):
                pname = f"p{pi}"
                if pi < n_required:
                    kind = "plain"
                    default = None
                elif pi < n_required + n_defaults:
                    kind = "plain"
                    default = rng.choice(["alpha", "beta", "gamma"])
                else:
                    # `+` counts as required for ordering; only `*` may follow
                    # default parameters.
                    kind = "star" if n_defaults > 0 else rng.choice(["star", "plus"])
                    default = None
                exported = kind != "plain" or rng.random() < 0.1
                params.append(
                    {
                        "kind": kind,
                        "name": pname,
                        "default": default,
                        "exported": exported,
                    }
                )
        info = {"name": name, "params": params}
        infos.append(info)
        attrs: list[str] = []
        if rng.random() < 0.35:
            lines.append(f"# doc for {name}")
        if pos > 0 and rng.random() < 0.25:
            attrs.append("[private]")
        if rng.random() < 0.35:
            attrs.append(f"[group('g{rng.randint(0, 2)}')]")
        if rng.random() < 0.2:
            attrs.append("[no-exit-message]")
        if attrs:
            lines.extend(attrs)
        param_parts = []
        for param in params:
            prefix = "$" if param["exported"] and param["kind"] != "plain" or (param["exported"] and param["default"] is not None) else ""
            if param["kind"] == "star":
                param_parts.append("*" + ("$" if param["exported"] else "") + param["name"])
            elif param["kind"] == "plus":
                param_parts.append("+" + ("$" if param["exported"] else "") + param["name"])
            else:
                prefix = "$" if param["exported"] else ""
                if param["default"] is not None:
                    param_parts.append(f"{prefix}{param['name']}={lit(param['default'])}")
                else:
                    param_parts.append(f"{prefix}{param['name']}")
        quiet = rng.random() < 0.65
        recipe_head = ("@" if quiet else "") + name + (" " + " ".join(param_parts) if param_parts else "")
        deps = ""
        if pos > 0:
            candidates = [
                earlier
                for earlier in infos[:-1]
                if all(
                    p["kind"] not in ("plain",) or p["default"] is not None
                    for p in earlier["params"]
                )
                and all(p["kind"] != "plus" for p in earlier["params"])
            ]
            if candidates and rng.random() < 0.35:
                dep = rng.choice(candidates)
                if dep["params"]:
                    dep_args = " ".join(
                        "'dep-arg'"
                        for dp in dep["params"]
                        if dp["kind"] == "plain" and dp["default"] is None
                    )
                    deps += f" ({dep['name']}{' ' + dep_args if dep_args else ''})"
                else:
                    deps += " " + dep["name"]
            if candidates and rng.random() < 0.15:
                post = rng.choice(candidates)
                if not post["params"]:
                    deps += " && " + post["name"]
        lines.append(recipe_head + ":" + deps)
        body_parts = []
        for param in params:
            body_parts.append("{{" + param["name"] + "}}")
        payload = f"{name}-" + "-".join(body_parts) if body_parts else name
        if rng.random() < 0.2:
            # line continuation in the body
            lines.append("  @echo " + payload + " \\")
            lines.append("    continued")
        else:
            lines.append(("  @" if rng.random() < 0.7 else "  ") + "echo " + payload)
        if rng.random() < 0.2:
            lines.append("  @echo {{ if 'a' == 'a' { 'yes' } else { 'no' } }}")
        lines.append("")
    source = "\n".join(lines) + "\n"

    invocations: list[Invocation] = [
        inv("--list"),
        inv("--summary"),
        inv("--groups"),
        inv("--variables"),
        inv("--dump"),
        inv("--dump", "--dump-format", "json"),
        inv("--usage", rng.choice(recipe_names)),
        inv("--show", rng.choice(recipe_names)),
        inv("--fmt", "--check"),
        inv(),
    ]
    for info in infos[1:]:
        args = ["--dry-run"] if rng.random() < 0.15 else []
        for param in info["params"]:
            if param["kind"] == "plain":
                if param["default"] is None or rng.random() < 0.5:
                    args.append(rng.choice(["val0", "val1", "val-two"]))
            elif param["kind"] == "plus":
                count = rng.randint(1, 2)
                args.extend(rng.choice(["va", "vb"]) for _ in range(count))
            else:
                count = rng.randint(0, 2)
                args.extend(rng.choice(["vs", "vt"]) for _ in range(count))
        invocations.append(inv(info["name"], *args))
    # Occasionally invoke default with explicit arguments if it somehow has none.
    if rng.random() < 0.5:
        invocations.append(inv("default"))
    if rng.random() < 0.5:
        invocations.append(inv("missing-recipe"))
    return Case(
        name=f"recipe-{index:04d}",
        group="random-recipe",
        files={"justfile": source},
        invocations=invocations,
    )


def gen_project_case(rng: random.Random, index: int) -> Case:
    flavor = index % 8
    env = {"DIFF_ENV": rng.choice(["envvalue", "another", ""])}
    files: dict[str, str | bytes] = {}
    invocations: list[Invocation] = []
    if flavor == 0:
        # external module + alias
        val = rng.choice(["alpha", "beta", "gamma"])
        files = {
            "justfile": "mod m\n\nalias root := m::r\n",
            "m.just": f"""
v := {lit(val)}

@r x='default':
  @echo module {{{{v}}}} {{{{x}}}} {{{{module_path()}}}}

@default:
  @echo module-default
""",
        }
        invocations = [
            inv("--list"),
            inv("--list", "--list-submodules"),
            inv("--summary"),
            inv("--dump"),
            inv("--dump", "--dump-format", "json"),
            inv("m"),
            inv("m", "r"),
            inv("m::r", "cli"),
            inv("root"),
            inv("--usage", "m::r"),
            inv("--show", "m::r"),
            inv("--fmt", "--check"),
        ]
    elif flavor == 1:
        # imports
        val = rng.choice(["I1", "I2", "I3"])
        files = {
            "justfile": """
import 'inc.just'
import? 'absent.just'

@main:
  @echo main {{imported}} {{uppercase('x')}}
""",
            "inc.just": f"""
import 'nested.just'

imported := {lit(val)}
marker := 'H'

@imported-recipe:
  @echo from-import {{{{marker}}}}
""",
            "nested.just": "@nested:\n  @echo nested\n",
        }
        invocations = [
            inv("--list"),
            inv("--list", "--unsorted"),
            inv("--summary"),
            inv("main"),
            inv("imported-recipe"),
            inv("nested"),
            inv("--dump"),
            inv("--dump", "--dump-format", "json"),
            inv("--show", "imported-recipe"),
            inv("--evaluate"),
            inv("--fmt", "--check"),
        ]
    elif flavor == 2:
        # dotenv
        present = rng.random() < 0.8
        files = {
            "justfile": """
set dotenv-load

@show:
  @echo "${DOTENV_KEY:-unset}|${OTHER:-unset}|{{env('DOTENV_KEY', 'fallback')}}"
""",
        }
        if present:
            files[".env"] = f"DOTENV_KEY={rng.choice(['file1', 'file2'])}\nOTHER=other\n"
        invocations = [
            inv("show", env=env),
            inv("show", env={**env, "DOTENV_KEY": "fromenv"}),
            inv("--no-dotenv", "show", env={**env, "DOTENV_KEY": "fromenv"}),
            inv("--dump", env=env),
            inv("--evaluate", env=env),
        ]
    elif flavor == 3:
        # export / positional / quiet / ignore-comments selected
        setting = rng.choice(["export", "positional-arguments", "ignore-comments", "quiet"])
        val = rng.choice(["V1", "V2"])
        if setting == "positional-arguments":
            source = f"""
set positional-arguments

@r a='{val}' b='two':
  @echo "$1|$2|{{{{a}}}}|{{{{b}}}}"
"""
        elif setting == "quiet":
            source = f"""
set quiet

@r a='{val}':
  echo quiet {{a}}
  @echo quiet2 {{a}}
"""
        elif setting == "ignore-comments":
            source = f"""
set ignore-comments

@r:
  # {{ error('ignored') }}
  @echo {val}
"""
        else:
            source = f"""
set export

VAR := {lit(val)}

@r:
  @echo "$VAR|{{{{VAR}}}}"
"""
        files = {"justfile": source}
        invocations = [
            inv("--list", env=env),
            inv("r", env=env),
            inv("r", "arg", env=env),
            inv("--dump", env=env),
            inv("--fmt", "--check", env=env),
            inv("--evaluate", env=env),
        ]
    elif flavor == 4:
        # lists
        files = {
            "justfile": """
set unstable
set lists

items := ['one', 'two words']
more := items ++ ['three']
s := show(more)
j := join_list(more, '/')
n := len(more)

@default:
  @echo '{{s}}'
  @echo '{{j}} {{n}}'
  @echo '{{more}}'
""",
        }
        invocations = [
            inv("--evaluate"),
            inv("--dump"),
            inv("--dump", "--dump-format", "json"),
            inv(),
            inv("--fmt", "--check"),
        ]
    elif flavor == 5:
        # inline module (unstable)
        val = rng.choice(["IN1", "IN2"])
        files = {
            "justfile": f"""
mod inner::
  val := {lit(val)}
  @r x='d':
    @echo inner {{{{val}}}} {{{{x}}}} {{{{module_path()}}}}
  mod deep::
    @z:
      @echo deep {{{{module_path()}}}}
""",
        }
        invocations = [
            inv("--unstable", "--list"),
            inv("--unstable", "--list", "--list-submodules"),
            inv("--unstable", "--summary"),
            inv("--unstable", "inner", "r", "arg"),
            inv("--unstable", "inner::deep::z"),
            inv("--unstable", "--usage", "inner::r"),
            inv("--unstable", "--dump"),
            inv("--unstable", "--dump", "--dump-format", "json"),
            inv("--unstable", "--fmt", "--check"),
        ]
    elif flavor == 6:
        # glob imports
        files = {
            "justfile": """
set unstable
import glob 'pieces/*.just'
""",
            "pieces/a.just": "@a:\n  @echo A\n",
            "pieces/b.just": "@b:\n  @echo B\n",
        }
        invocations = [
            inv("--list"),
            inv("--list", "--unsorted"),
            inv("--summary"),
            inv("a"),
            inv("b"),
            inv("--dump"),
            inv("--dump", "--dump-format", "json"),
        ]
    else:
        # fallback search
        files = {
            "justfile": "root:\n  @echo root\n",
            "sub/justfile": "set fallback\n\nsub:\n  @echo sub\n",
        }
        invocations = [
            inv("root", cwd="sub"),
            inv("sub", cwd="sub"),
            inv("--list", cwd="sub"),
            inv("--list", cwd="."),
            inv("--dump", cwd="sub"),
            inv("sub"),
        ]
    # Add one more command broadens CLI coverage uniformly.
    invocations.append(inv("--groups", cwd=invocations[-1].cwd, env=env))
    return Case(
        name=f"project-{index:04d}",
        group="random-project",
        files=files,
        invocations=invocations,
    )


def make_fuzz_cases(seed: int, count: int) -> list[Case]:
    if count <= 0:
        return []
    rng = random.Random(seed)
    cases: list[Case] = []
    for i in range(count):
        roll = rng.random()
        if roll < 0.40:
            cases.append(gen_expr_case(rng, i))
        elif roll < 0.72:
            cases.append(gen_recipe_case(rng, i))
        else:
            cases.append(gen_project_case(rng, i))
    return cases


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def resolve_binary(value: str, option: str) -> str:
    if os.sep in value or (os.altsep and os.altsep in value):
        path = os.path.abspath(value)
        if not os.path.isfile(path):
            sys.exit(f"error: {option} binary not found: {value}")
        if not os.access(path, os.X_OK):
            sys.exit(f"error: {option} binary is not executable: {value}")
        return path
    found = shutil.which(value)
    if not found:
        sys.exit(f"error: {option} binary not found on PATH: {value}")
    return os.path.abspath(found)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic differential test harness: blood-just vs upstream just.",
        epilog=(
            "Exit status is 0 when all selected invocations match, 1 when any "
            "invocation differs, and 2 on harness usage errors."
        ),
    )
    parser.add_argument("--blood", default="./blood-just", help="blood-just binary (default: ./blood-just)")
    parser.add_argument("--just", dest="upstream", default="just", help="upstream just binary (default: just)")
    parser.add_argument(
        "--cases",
        type=int,
        default=300,
        help="number of seeded randomized cases to add to the targeted suite (default: 300; 0 disables)",
    )
    parser.add_argument("--seed", type=int, default=1, help="seed for randomized cases (default: 1)")
    parser.add_argument(
        "--filter",
        action="append",
        metavar="SUBSTR",
        help="only run cases whose group/name contains SUBSTR (repeatable, OR semantics)",
    )
    parser.add_argument("--list-cases", action="store_true", help="list selected case identifiers and exit")
    parser.add_argument("--verbose", "-v", action="store_true", help="print each case identifier as it runs")
    parser.add_argument("--max-failures", type=int, default=20, help="maximum mismatch details to print (default: 20)")
    parser.add_argument("--max-diff-lines", type=int, default=40, help="maximum diff lines per stream (default: 40)")
    parser.add_argument("--fail-fast", action="store_true", help="stop after the first mismatching case")
    parser.add_argument("--keep", action="store_true", help="keep the temporary fixture directories")
    args = parser.parse_args(argv)

    if args.cases < 0:
        parser.error("--cases must be >= 0")
    if args.max_failures < 0:
        parser.error("--max-failures must be >= 0")

    blood = resolve_binary(args.blood, "--blood")
    upstream = resolve_binary(args.upstream, "--just")

    targeted = make_targeted_cases()
    fuzz = make_fuzz_cases(args.seed, args.cases)
    cases = targeted + fuzz

    if args.filter:
        filters = args.filter
        selected = [c for c in cases if any(f in c.ident for f in filters)]
    else:
        selected = cases

    if args.list_cases:
        for case in selected:
            print(case.ident)
        return 0

    if not selected:
        print("no cases selected", file=sys.stderr)
        return 2

    tmp_parent = os.environ.get("BLOOD_DIFF_TMPDIR")
    if tmp_parent:
        os.makedirs(tmp_parent, exist_ok=True)
    elif os.path.isdir("/tmp/opencode") and os.access("/tmp/opencode", os.W_OK):
        tmp_parent = "/tmp/opencode"
    work_root = Path(tempfile.mkdtemp(prefix="blood-just-diff-", dir=tmp_parent))
    start = time.monotonic()
    total_invocations = 0
    total_processes = 0
    mismatched_invocations = 0
    mismatched_cases: set[str] = set()
    printed_details = 0
    group_totals: dict[str, int] = {}
    group_mismatches: dict[str, int] = {}
    try:
        for i, case in enumerate(selected):
            group_totals[case.group] = group_totals.get(case.group, 0) + 1
            if args.verbose:
                print(f"[{i + 1}/{len(selected)}] {case.ident}", flush=True)
            mismatches = run_case(case, i, work_root, blood, upstream)
            total_invocations += len(case.invocations)
            total_processes += 2 * len(case.invocations)
            if mismatches:
                mismatched_cases.add(case.ident)
                group_mismatches[case.group] = group_mismatches.get(case.group, 0) + 1
                mismatched_invocations += len(mismatches)
                for mismatch in mismatches:
                    if printed_details < args.max_failures:
                        print_mismatch(mismatch, work_root, args.max_diff_lines)
                        printed_details += 1
                    elif args.max_failures > 0:
                        print(f"(mismatch details suppressed for {case.ident}; limit {args.max_failures})")
                        args.max_failures = 0
                if args.fail_fast:
                    break
    finally:
        elapsed = time.monotonic() - start
        if args.keep:
            print(f"kept fixtures: {work_root}")
        else:
            shutil.rmtree(work_root, ignore_errors=True)

    print()
    print(
        f"ran {len(selected)} cases, {total_invocations} invocations, "
        f"{total_processes} process runs in {elapsed:.2f}s"
    )
    print(f"binaries: blood={blood} upstream={upstream}")
    if mismatched_cases:
        print(
            f"FAIL: {len(mismatched_cases)} mismatched cases, "
            f"{mismatched_invocations} mismatched invocations, "
            f"{len(mismatched_cases) * 100.0 / len(selected):.1f}% of cases"
        )
    else:
        print(f"PASS: all {len(selected)} cases matched")
    for group in sorted(group_totals):
        bad = group_mismatches.get(group, 0)
        print(f"  {group}: {group_totals[group] - bad}/{group_totals[group]} matched")
    return 1 if mismatched_cases else 0


if __name__ == "__main__":
    sys.exit(main())
