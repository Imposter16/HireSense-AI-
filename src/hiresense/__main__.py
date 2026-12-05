"""Allow ``python -m hiresense`` to run the temporary CLI."""

from hiresense.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
