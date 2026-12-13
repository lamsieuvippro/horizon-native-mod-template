#!/usr/bin/env python3
"""Turn the tail of a log file into one GitHub annotation.

A workflow whose failure only exists in the run log is hard to read from a network that
cannot reach the log's host (the runner uploads it elsewhere); an annotation is served by
the API itself. The message is a single line: `%` and newline escaped as GitHub expects.
"""
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: annotate_log.py <log file>')
    lines = [line.rstrip() for line in
             Path(sys.argv[1]).read_text(encoding='utf-8', errors='replace').splitlines()]
    lines = [line for line in lines if line.strip()][-14:]
    if not lines:
        lines = ['(the log is empty)']
    print('::error::' + '%0A'.join(line.replace('%', '%25') for line in lines))


if __name__ == '__main__':
    main()
