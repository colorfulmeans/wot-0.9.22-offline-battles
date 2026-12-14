#!/usr/bin/env python3
"""Validate/export the source-backed SPG area library. No network at runtime."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
PREFIX = ROOT / 'src/res/scripts/client'
sys.path.insert(0, str(PREFIX))
from gui.mods.offline_lan_0922 import spg_positions

SOURCE = ROOT / 'spg_positions/positions_0922.json'
OUTPUT = PREFIX / 'gui/mods/offline_lan_0922/spg_position_data.py'


def generated(text):
    # Do not embed executable input or unterminated string literals.
    data = json.loads(text)
    spg_positions.validate_catalog(data)
    canonical = json.dumps(data, ensure_ascii=True, sort_keys=True, indent=2) + '\n'
    if "'''" in canonical:
        raise ValueError('catalog text contains a reserved string delimiter')
    return ('from __future__ import absolute_import\n\n'
            '"""Generated from spg_positions/positions_0922.json; do not edit by hand."""\n\n'
            'import json\n\nCATALOG = json.loads(r\'\'\'\n' + canonical + "'''\n)\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    text = args.source.read_text(encoding='utf8')
    output = generated(text)
    if args.generate:
        OUTPUT.write_text(output, encoding='utf8')
    if args.check:
        if OUTPUT.read_text(encoding='utf8') != output:
            raise SystemExit('Bundled SPG data differs; run --generate')
    print('PASS catalog schema/provenance and generated data:', len(json.loads(text)['maps']), 'maps')


if __name__ == '__main__':
    main()
