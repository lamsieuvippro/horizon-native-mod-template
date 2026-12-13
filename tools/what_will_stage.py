#!/usr/bin/env python3
"""Say which of a game folder's mods will be compiled and which are only carried.

A dispatched id can be either kind. A bundle (`.hnmod`, in `horizon-native-mods/`) is
unpacked and compiled into the staged source; a content mod (`.hmod`, in `horizon-mods/`)
is assets the game reads at runtime and is not part of the source at all. Staging a folder
that holds only content mods therefore stages nothing, which is correct and looks like a
failed run unless it says so.
"""
import glob
import os
import sys


def main():
    if len(sys.argv) != 2:
        raise SystemExit('usage: what_will_stage.py GAME')
    game = sys.argv[1]
    bundles = sorted(os.path.basename(p) for p in glob.glob(f'{game}/horizon-native-mods/*.hnmod'))
    content = sorted(os.path.basename(p) for p in glob.glob(f'{game}/horizon-mods/*.hmod'))
    if content:
        print(f'::notice::{len(content)} content mod(s) carried as assets, not compiled: '
              + ', '.join(content))
    print(f'::notice::{len(bundles)} bundle(s) will be staged into the source: '
          + (', '.join(bundles) or 'none'))


if __name__ == '__main__':
    main()
