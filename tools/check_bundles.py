#!/usr/bin/env python3
"""Read packaged `.hnmod` files back as the installer and the launcher do.

`python3 tools/package.py > target/bundles.json` then

    python3 tools/check_bundles.py target/bundles.json

checks every file `package.py` reported: the installer's reader (`tools/install.py`, the
registry's own path, file-kind, id and revision rules) must accept it, and the manifest
must say the revisions the packaging reported.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install  # noqa: E402


def main():
    entries = json.loads(Path(sys.argv[1]).read_text())
    for entry in entries:
        kind, files, manifest = install.inspect(Path(entry['file']), entry['id'])
        assert kind == 'native', entry['id']
        assert manifest['horizon'] == entry['horizon'], entry['id']
        assert manifest['mixins'] == entry['mixins'], entry['id']
        assert manifest['version'] == entry['version'], entry['id']
        print(json.dumps({'id': entry['id'], 'version': manifest['version'], 'files': len(files)}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
