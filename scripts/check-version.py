#!/usr/bin/env python3
import argparse
import json
import re
from pathlib import Path
root = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument('--tag')
parser.add_argument('--notes', type=Path, help='Write the matching changelog section for GitHub Releases')
args = parser.parse_args()
versions = [json.loads((root/'extension/manifest.json').read_text())['version'],
            json.loads((root/'package.json').read_text())['version'],
            re.search(r'^version = "([^"]+)"', (root/'pyproject.toml').read_text(), re.M)[1]]
assert len(set(versions)) == 1, versions
if args.tag:
    assert args.tag == 'v' + versions[0], (args.tag, versions)
if args.notes:
    changelog = (root/'CHANGELOG.md').read_text()
    sections = re.split(r'^## ', changelog, flags=re.M)[1:]
    matches = [s for s in sections if s.split()[0] == versions[0]]
    if len(matches) != 1 or not matches[0].partition('\n')[2].strip():
        parser.error('Missing or duplicate changelog entry for ' + versions[0])
    args.notes.write_text(matches[0].partition('\n')[2].strip() + '\n')
print('Version consistent:', versions[0])
