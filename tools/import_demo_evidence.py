#!/usr/bin/env python3
"""Import the synthetic fixture into a fresh isolated demo profile only."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from radar.commercial.cohort_evidence import import_demo_profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", required=True, type=Path,
                        help="New, empty directory whose name contains 'demo'.")
    parser.add_argument("--fixture", type=Path, default=None,
                        help="Optional path to the reviewed synthetic JSON fixture.")
    args = parser.parse_args()
    result = import_demo_profile(args.home, args.fixture,
                                 live_home=os.environ.get("PHARMARADAR_HOME"))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
