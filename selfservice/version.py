"""Baked-in version; no Git or runtime override required."""
from pathlib import Path
VERSION = Path(__file__).with_name("VERSION").read_text(encoding="ascii").strip()
if __name__ == "__main__":
    print(VERSION)
