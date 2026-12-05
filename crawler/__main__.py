"""
CLI:  python -m crawler <url> [<url> ...] [--no-body]
"""
import argparse
import json
import sys

from .core import crawl


def main():
    ap = argparse.ArgumentParser(prog="crawler")
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--no-body", action="store_true", help="leave body text out of the output")
    args = ap.parse_args()

    results = [crawl(u, include_body=not args.no_body) for u in args.urls]
    json.dump(results[0] if len(results) == 1 else results, sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == "__main__":
    main()
