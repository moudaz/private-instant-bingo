#!/usr/bin/env python3
"""Bundle the app into a single runnable file: dist/bingo.pyz (run with `python3 dist/bingo.pyz`)."""

import pathlib
import zipapp

ROOT = pathlib.Path(__file__).resolve().parent


def include(path):
    return path.parts[0] == "bingo" and "__pycache__" not in path.parts


def main():
    out = ROOT / "dist" / "bingo.pyz"
    out.parent.mkdir(exist_ok=True)
    zipapp.create_archive(ROOT, out, interpreter="/usr/bin/env python3",
                          main="bingo.server:main", filter=include, compressed=True)
    print(f"Built {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
