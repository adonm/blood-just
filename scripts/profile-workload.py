#!/usr/bin/env python3
"""Run a deterministic workload through an instrumented just binary to collect PGO data.

Usage: scripts/profile-workload.py BINARY [REPS]
"""
import os
import shutil
import subprocess
import sys
import tempfile

SMALL = """# sample justfile
set shell := ['sh', '-cu']
x := 'hello'
y := x + ' world'

# greet someone
greet name='world':
  echo {{y}} {{name}}

build: greet
  echo built
"""


def make_large(directory, count=300):
    lines = ['set shell := ["sh", "-cu"]', 'x := "hello"', '']
    for i in range(count):
        lines += [f'# recipe {i}', f'r{i} a b="default":', f'  @echo {{{{a}}}} {{{{b}}}} {i}', '']
    with open(os.path.join(directory, 'justfile'), 'w') as f:
        f.write('\n'.join(lines))


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    binary = os.path.abspath(sys.argv[1])
    reps = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    root = tempfile.mkdtemp(prefix='blood-just-profile-')
    try:
        small = os.path.join(root, 'small')
        large = os.path.join(root, 'large')
        os.makedirs(small)
        os.makedirs(large)
        with open(os.path.join(small, 'justfile'), 'w') as f:
            f.write(SMALL)
        make_large(large)
        small_runs = [
            ['--version'],
            ['--list'],
            ['--evaluate', 'y'],
            ['--dry-run', 'build'],
        ]
        large_runs = [
            ['--list'],
            ['--dump'],
            ['--dump', '--dump-format', 'json'],
            ['r0', 'a', 'b'],
        ]
        for _ in range(reps):
            for cwd, runs in ((small, small_runs), (large, large_runs)):
                for args in runs:
                    subprocess.run(
                        [binary] + args,
                        cwd=cwd,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=True,
                    )
    finally:
        shutil.rmtree(root)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
