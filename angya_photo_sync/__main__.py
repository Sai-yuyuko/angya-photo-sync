"""Entrypoint for `python -m angya_photo_sync`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
