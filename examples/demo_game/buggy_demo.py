"""Compatibility entry point for the bundled TownSquare demo."""

from openplaytest.demos.buggy_demo import TownSquare, main

__all__ = ["TownSquare", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
