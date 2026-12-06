"""Explicit PostgreSQL schema bootstrap command."""

from __future__ import annotations

import sys

from hiresense import config
from hiresense.config import StorageConfigurationError
from hiresense.db import PostgresDatabase


def main() -> None:
    """Create the initial managed schema using a one-off privileged DSN."""
    try:
        settings = config.bootstrap_database_config()
        runtime_role = config.database_runtime_role()
        PostgresDatabase(settings).bootstrap(runtime_role)
    except StorageConfigurationError as exc:
        print(f"PostgreSQL bootstrap refused: {exc}", file=sys.stderr)
        raise SystemExit(2) from None

    print(
        "HireSense PostgreSQL schema created with forced workspace RLS. "
        "Application startup will only validate it. Run "
        "hiresense-db-validate with the restricted runtime credential."
    )


def validate_main() -> None:
    """Validate managed schema and runtime-role safety without changing data."""
    try:
        settings = config.runtime_database_config()
        PostgresDatabase(settings, "0" * 64).initialize()
    except StorageConfigurationError as exc:
        print(f"PostgreSQL validation refused: {exc}", file=sys.stderr)
        raise SystemExit(2) from None

    print(
        "PostgreSQL schema, forced workspace RLS, and restricted runtime "
        "role validated."
    )


if __name__ == "__main__":
    main()
