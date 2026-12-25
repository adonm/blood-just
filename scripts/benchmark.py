#!/usr/bin/env python3
"""Benchmark blood-just against an upstream just binary.

Usage: scripts/benchmark.py [--blood PATH] [--just PATH]
Defaults: --blood ./blood-just, --just just
"""
import argparse
import os
import shutil
import statistics
import subprocess
import tempfile
import time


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


def make_aliases(directory, count=200):
    lines = [f'r{i}:' for i in range(count)]
    lines += [f'alias a{i} := r{i}' for i in range(count)]
    with open(os.path.join(directory, 'justfile'), 'w') as f:
        f.write('\n'.join(lines) + '\n')


def make_chain(directory, count=400):
    lines = ['r0:', '  @true']
    for i in range(1, count):
        lines += [f'r{i}: r{i - 1}', '  @true']
    with open(os.path.join(directory, 'justfile'), 'w') as f:
        f.write('\n'.join(lines) + '\n')


def make_comments(directory, count=6400):
    with open(os.path.join(directory, 'justfile'), 'w') as f:
        f.write('# comment line\n' * count)


def time_cmd(binary, args, cwd, reps):
    for _ in range(2):
        subprocess.run([binary] + args, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    samples = []
    rc = 0
    for _ in range(reps):
        start = time.perf_counter_ns()
        result = subprocess.run([binary] + args, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        rc = result.returncode
        samples.append((time.perf_counter_ns() - start) / 1e6)
    return statistics.median(samples), rc


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--blood', default='./blood-just')
    parser.add_argument('--just', default='just')
    args = parser.parse_args()
    blood = os.path.abspath(args.blood)
    upstream = shutil.which(args.just) or args.just

    root = tempfile.mkdtemp(prefix='blood-just-bench-')
    try:
        small = os.path.join(root, 'small'); os.makedirs(small)
        large = os.path.join(root, 'large'); os.makedirs(large)
        aliases = os.path.join(root, 'aliases'); os.makedirs(aliases)
        chain = os.path.join(root, 'chain'); os.makedirs(chain)
        comments = os.path.join(root, 'comments'); os.makedirs(comments)
        with open(os.path.join(small, 'justfile'), 'w') as f:
            f.write(SMALL)
        make_large(large)
        make_aliases(aliases)
        make_chain(chain)
        make_comments(comments)
        workloads = [
            ('version', small, ['--version'], 25),
            ('list small', small, ['--list'], 25),
            ('evaluate small', small, ['--evaluate', 'y'], 25),
            ('dry-run small', small, ['--dry-run', 'build'], 25),
            ('list large (300)', large, ['--list'], 12),
            ('variables large (300)', large, ['--variables'], 12),
            ('dump large (300)', large, ['--dump'], 10),
            ('json large (300)', large, ['--dump', '--dump-format', 'json'], 10),
            ('list alias (200)', aliases, ['--list'], 12),
            ('list chain (400)', chain, ['--list'], 12),
            ('fmt check (6400 lines)', comments, ['--fmt', '--check'], 12),
        ]
        print(f"blood-just: {blood} ({os.path.getsize(blood):,} bytes)")
        print(f"upstream:   {upstream} ({os.path.getsize(upstream):,} bytes)\n")
        print(f"{'workload':20s} {'blood-just':>12s} {'upstream':>12s} {'ratio':>8s}")
        for name, cwd, cli, reps in workloads:
            b, brc = time_cmd(blood, cli, cwd, reps)
            j, jrc = time_cmd(upstream, cli, cwd, reps)
            if brc != 0 or jrc != 0:
                print(f"{name:20s} FAILED (rc {brc}/{jrc})")
                continue
            print(f"{name:20s} {b:9.2f} ms {j:10.2f} ms {b / j:7.2f}x")
    finally:
        shutil.rmtree(root)


if __name__ == '__main__':
    main()
