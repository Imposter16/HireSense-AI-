from __future__ import annotations

import sys
import types
from typing import Any

import pytest
from psycopg import sql
from psycopg._queries import PostgresQuery
from psycopg.adapt import Transformer

from hiresense import config
from hiresense.config import PostgresConfig, StorageConfigurationError
from hiresense.db import POSTGRES_SCHEMA_VERSION, PostgresDatabase


_WORKSPACE_TABLES = PostgresDatabase._TABLES
_POLICY = (
    "(workspace_id = "
    "current_setting('hiresense.workspace_id'::text, true))"
)


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []

    def fetchone(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


class _FakeRaw:
    def __init__(self, responses: dict[str, _Result] | None = None) -> None:
        self.responses = responses or {}
        self.queries: list[str] = []
        self.parameters: list[tuple[Any, ...] | list[Any]] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    @staticmethod
    def _query_text(query: Any) -> str:
        if isinstance(query, sql.Composable):
            return query.as_string(None)
        return str(query)

    def execute(
        self, query: Any, parameters: tuple[Any, ...] | list[Any] = ()
    ) -> _Result:
        query_text = self._query_text(query).strip()
        self.queries.append(query_text)
        self.parameters.append(parameters)
        normalized = " ".join(query_text.split())
        for prefix, result in self.responses.items():
            if normalized.startswith(prefix):
                return result
        return _Result()

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def _validated_runtime_raw(
    *,
    role_overrides: dict[str, Any] | None = None,
    schema_overrides: dict[str, Any] | None = None,
    owns_tables: bool = False,
) -> _FakeRaw:
    role = {
        "oid": 12,
        "rolsuper": False,
        "rolbypassrls": False,
        "rolcreatedb": False,
        "rolcreaterole": False,
        "rolinherit": False,
        "has_role_memberships": False,
        "database_create": False,
        "database_temp": False,
        "any_schema_create": False,
    }
    role.update(role_overrides or {})
    schema = {
        "schema_owner": False,
        "schema_create": False,
        "any_schema_create": False,
        "database_create": False,
        "database_temp": False,
        "inherits_schema_owner": False,
    }
    schema.update(schema_overrides or {})
    tables = [{"table_name": name} for name in (*_WORKSPACE_TABLES, "hiresense_schema_meta")]
    rls = [
        {"relname": name, "relrowsecurity": True, "relforcerowsecurity": True}
        for name in _WORKSPACE_TABLES
    ]
    policies = [
        {
            "tablename": name,
            "policyname": "hiresense_workspace_isolation",
            "permissive": "PERMISSIVE",
            "cmd": "ALL",
            "qual": _POLICY,
            "with_check": _POLICY,
        }
        for name in _WORKSPACE_TABLES
    ]
    return _FakeRaw(
        {
            "SELECT oid, rolsuper": _Result([role]),
            "SELECT roles.oid, rolsuper": _Result([role]),
            "SELECT n.nspowner": _Result([schema]),
            "SELECT EXISTS ( SELECT 1 FROM pg_class": _Result(
                [{"owns_tables": owns_tables}]
            ),
            "SELECT table_name FROM information_schema.tables": _Result(tables),
            "SELECT version FROM hiresense_schema_meta": _Result(
                [{"version": POSTGRES_SCHEMA_VERSION}]
            ),
            "SELECT cls.relname, cls.relrowsecurity": _Result(rls),
            "SELECT tablename, policyname": _Result(policies),
            "SELECT bool_and(has_table_privilege": _Result(
                [
                    {
                        "can_select": True,
                        "can_insert": True,
                        "can_update": True,
                        "can_delete": True,
                        "can_truncate": False,
                        "can_references": False,
                        "can_trigger": False,
                    }
                ]
            ),
            "SELECT has_table_privilege": _Result(
                [
                    {
                        "can_select": True,
                        "can_insert": False,
                        "can_update": False,
                        "can_delete": False,
                        "can_truncate": False,
                    }
                ]
            ),
            "SELECT COALESCE(bool_and(has_sequence_privilege": _Result(
                [
                    {
                        "can_use_sequences": True,
                        "can_select_sequences": True,
                        "can_update_sequences": False,
                    }
                ]
            ),
        }
    )


def _settings() -> PostgresConfig:
    return PostgresConfig(
        database_url="postgresql://synthetic-user:synthetic-pass@db.invalid/hire",
        database_sslmode="verify-full",
        database_schema="hiresense",
    )


def test_bootstrap_credentials_do_not_fall_back_to_runtime_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("streamlit")
    module.secrets = {}
    monkeypatch.setitem(sys.modules, "streamlit", module)
    monkeypatch.setenv(
        "HIRESENSE_DATABASE_URL",
        "postgresql://runtime:synthetic-pass@db.invalid/hire",
    )
    monkeypatch.delenv("HIRESENSE_DATABASE_BOOTSTRAP_URL", raising=False)

    with pytest.raises(
        StorageConfigurationError, match="HIRESENSE_DATABASE_BOOTSTRAP_URL"
    ):
        config.bootstrap_database_config()


def test_runtime_database_config_is_separate_and_needs_no_s3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = types.ModuleType("streamlit")
    module.secrets = {}
    monkeypatch.setitem(sys.modules, "streamlit", module)
    monkeypatch.delenv("HIRESENSE_DATABASE_URL", raising=False)
    monkeypatch.setenv(
        "HIRESENSE_DATABASE_BOOTSTRAP_URL",
        "postgresql://bootstrap:synthetic-pass@db.invalid/hire",
    )

    with pytest.raises(StorageConfigurationError, match="HIRESENSE_DATABASE_URL"):
        config.runtime_database_config()


def test_explicit_bootstrap_creates_schema_and_grants_runtime_only_dml(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _FakeRaw(
        {
            "SELECT roles.rolname AS role_name, rolsuper": _Result(
                [
                    {
                        "role_name": "hiresense_bootstrap",
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": True,
                        "has_role_memberships": False,
                    }
                ]
            ),
            "SELECT oid, rolcanlogin, rolsuper, rolbypassrls, rolcreatedb": _Result(
                [
                    {
                        "oid": 22,
                        "rolcanlogin": True,
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": False,
                        "database_temp": False,
                        "any_schema_create": False,
                        "has_role_memberships": False,
                    }
                ]
            ),
            "SELECT EXISTS ( SELECT 1 FROM pg_auth_members": _Result(
                [{"has_role_memberships": False}]
            ),
            "SELECT EXISTS (SELECT 1 FROM pg_namespace": _Result(
                [{"schema_exists": False}]
            ),
        }
    )
    database = PostgresDatabase(_settings())
    monkeypatch.setattr(database, "_connect", lambda: raw)

    database.bootstrap("hiresense_runtime")

    assert raw.committed
    assert raw.closed
    assert any(query.startswith('CREATE SCHEMA "hiresense"') for query in raw.queries)
    assert sum(query.startswith("CREATE TABLE") for query in raw.queries) == 6
    assert sum("ENABLE ROW LEVEL SECURITY" in query for query in raw.queries) == 5
    assert sum("FORCE ROW LEVEL SECURITY" in query for query in raw.queries) == 5
    assert any(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE" in query
        for query in raw.queries
    )
    assert any(
        "GRANT USAGE, SELECT ON ALL SEQUENCES" in query
        for query in raw.queries
    )
    runtime_grants = [
        query for query in raw.queries if " TO \"hiresense_runtime\"" in query
    ]
    assert runtime_grants
    assert all("CREATE" not in query for query in runtime_grants)


def test_bootstrap_refuses_any_existing_schema_without_modifying_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _FakeRaw(
        {
            "SELECT roles.rolname AS role_name, rolsuper": _Result(
                [
                    {
                        "role_name": "hiresense_bootstrap",
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": True,
                        "has_role_memberships": False,
                    }
                ]
            ),
            "SELECT oid, rolcanlogin, rolsuper, rolbypassrls, rolcreatedb": _Result(
                [
                    {
                        "oid": 22,
                        "rolcanlogin": True,
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": False,
                        "database_temp": False,
                        "any_schema_create": False,
                    }
                ]
            ),
            "SELECT EXISTS ( SELECT 1 FROM pg_auth_members": _Result(
                [{"has_role_memberships": False}]
            ),
            "SELECT EXISTS (SELECT 1 FROM pg_namespace": _Result(
                [{"schema_exists": True}]
            ),
        }
    )
    database = PostgresDatabase(_settings())
    monkeypatch.setattr(database, "_connect", lambda: raw)

    with pytest.raises(StorageConfigurationError, match="never migrated"):
        database.bootstrap("hiresense_runtime")

    assert raw.rolled_back
    assert not any(query.startswith("CREATE SCHEMA") for query in raw.queries)


def test_bootstrap_refuses_runtime_role_with_temporary_privilege(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PostgreSQL's default PUBLIC grant must be revoked before bootstrapping."""
    raw = _FakeRaw(
        {
            "SELECT roles.rolname AS role_name, rolsuper": _Result(
                [
                    {
                        "role_name": "hiresense_bootstrap",
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": True,
                        "has_role_memberships": False,
                    }
                ]
            ),
            "SELECT oid, rolcanlogin, rolsuper, rolbypassrls, rolcreatedb": _Result(
                [
                    {
                        "oid": 22,
                        "rolcanlogin": True,
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": False,
                        "database_temp": True,
                        "any_schema_create": False,
                    }
                ]
            ),
        }
    )
    database = PostgresDatabase(_settings())
    monkeypatch.setattr(database, "_connect", lambda: raw)

    with pytest.raises(StorageConfigurationError, match="must be LOGIN"):
        database.bootstrap("hiresense_runtime")

    assert any("'TEMPORARY'" in query for query in raw.queries)
    assert raw.rolled_back
    assert not any(query.startswith("CREATE SCHEMA") for query in raw.queries)


def test_runtime_startup_validates_schema_without_issuing_ddl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _validated_runtime_raw()
    database = PostgresDatabase(_settings(), "a" * 64)
    monkeypatch.setattr(database, "_connect", lambda: raw)

    database.initialize()

    assert raw.committed
    assert not any(
        query.lstrip().upper().startswith(
            ("CREATE ", "ALTER ", "DROP ", "GRANT ", "REVOKE ")
        )
        for query in raw.queries
    )


@pytest.mark.parametrize(
    "role_override",
    [
        {"rolsuper": True},
        {"rolbypassrls": True},
        {"rolcreatedb": True},
        {"rolcreaterole": True},
        {"rolinherit": True},
        {"has_role_memberships": True},
    ],
)
def test_runtime_rejects_privileged_or_inheriting_roles(
    role_override: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    raw = _validated_runtime_raw(role_overrides=role_override)
    database = PostgresDatabase(_settings(), "b" * 64)
    monkeypatch.setattr(database, "_connect", lambda: raw)

    with pytest.raises(StorageConfigurationError, match="runtime PostgreSQL role"):
        database.initialize()

    assert raw.rolled_back


@pytest.mark.parametrize(
    ("schema_override", "owns_tables"),
    [
        ({"schema_owner": True}, False),
        ({"schema_create": True}, False),
        ({"any_schema_create": True}, False),
        ({"database_create": True}, False),
        ({"database_temp": True}, False),
        ({"inherits_schema_owner": True}, False),
        ({}, True),
    ],
)
def test_runtime_rejects_ownership_and_ddl_privileges(
    schema_override: dict[str, Any],
    owns_tables: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = _validated_runtime_raw(
        schema_overrides=schema_override, owns_tables=owns_tables
    )
    database = PostgresDatabase(_settings(), "c" * 64)
    monkeypatch.setattr(database, "_connect", lambda: raw)

    with pytest.raises(StorageConfigurationError, match="runtime PostgreSQL role"):
        database.initialize()

    assert raw.rolled_back


def test_every_validation_query_parses_with_real_psycopg_placeholders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Guard the SQL text against psycopg's client-side %-placeholder parser.

    The fake connection used by the other tests never sees psycopg's query
    conversion, so a literal ``%`` in a validation statement (for example
    ``format('%I.%I', ...)``) previously passed the suite and then failed
    against a real database. Every statement the validator sends, together
    with its real parameters, must convert through the installed driver.
    """
    raw = _validated_runtime_raw()
    database = PostgresDatabase(_settings(), "d" * 64)
    monkeypatch.setattr(database, "_connect", lambda: raw)

    database.initialize()

    assert any("has_table_privilege" in query for query in raw.queries)
    assert len(raw.queries) == len(raw.parameters)
    for query, parameters in zip(raw.queries, raw.parameters):
        converted = PostgresQuery(Transformer())
        converted.convert(query.encode("utf-8"), parameters)


def test_workspace_and_search_path_settings_are_transaction_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PoolBackend:
        settings: dict[str, str] = {}

    backend = PoolBackend()

    class PooledConnection(_FakeRaw):
        def execute(
            self, query: Any, parameters: tuple[Any, ...] | list[Any] = ()
        ) -> _Result:
            query_text = self._query_text(query)
            self.queries.append(query_text)
            self.parameters.append(parameters)
            if query_text.startswith("SELECT set_config("):
                name = query_text.split("'")[1]
                backend.settings[name] = str(parameters[0])
            return _Result()

        def commit(self) -> None:
            self.committed = True
            backend.settings.clear()

        def rollback(self) -> None:
            self.rolled_back = True
            backend.settings.clear()

    connections: list[PooledConnection] = []

    def connect() -> PooledConnection:
        connection = PooledConnection()
        connections.append(connection)
        return connection

    first = PostgresDatabase(_settings(), "a" * 64)
    second = PostgresDatabase(_settings(), "b" * 64)
    monkeypatch.setattr(first, "_connect", connect)
    monkeypatch.setattr(second, "_connect", connect)

    with first.connection():
        assert backend.settings["hiresense.workspace_id"] == "a" * 64
        assert backend.settings["search_path"] == 'pg_catalog, "hiresense"'
    assert backend.settings == {}

    with second.connection():
        assert backend.settings["hiresense.workspace_id"] == "b" * 64
        assert backend.settings["search_path"] == 'pg_catalog, "hiresense"'
    assert backend.settings == {}

    for connection in connections:
        setting_queries = [
            query for query in connection.queries
            if query.startswith("SELECT set_config(")
        ]
        assert len(setting_queries) == 2
        assert all(query.endswith(", true)") for query in setting_queries)


def test_bootstrap_ddl_uses_application_schema_before_pg_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unqualified bootstrap DDL must target the app schema, not pg_catalog."""
    raw = _FakeRaw(
        {
            "SELECT roles.rolname AS role_name, rolsuper": _Result(
                [
                    {
                        "role_name": "hiresense_bootstrap",
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": True,
                        "has_role_memberships": False,
                    }
                ]
            ),
            "SELECT oid, rolcanlogin, rolsuper, rolbypassrls, rolcreatedb": _Result(
                [
                    {
                        "oid": 22,
                        "rolcanlogin": True,
                        "rolsuper": False,
                        "rolbypassrls": False,
                        "rolcreatedb": False,
                        "rolcreaterole": False,
                        "rolinherit": False,
                        "database_create": False,
                        "database_temp": False,
                        "any_schema_create": False,
                    }
                ]
            ),
            "SELECT EXISTS ( SELECT 1 FROM pg_auth_members": _Result(
                [{"has_role_memberships": False}]
            ),
            "SELECT EXISTS (SELECT 1 FROM pg_namespace": _Result(
                [{"schema_exists": False}]
            ),
        }
    )
    database = PostgresDatabase(_settings())
    monkeypatch.setattr(database, "_connect", lambda: raw)

    database.bootstrap("hiresense_runtime")

    assert raw.committed
    bootstrap_paths = [
        str(parameters[0])
        for query, parameters in zip(raw.queries, raw.parameters)
        if "set_config('search_path'" in query
    ]
    assert bootstrap_paths == ['"hiresense", pg_catalog']

    ddl_prefixes = (
        "CREATE TABLE",
        "CREATE INDEX",
        "ALTER TABLE",
        "CREATE POLICY",
    )
    ddl = [
        query
        for query in raw.queries
        if query.lstrip().upper().startswith(ddl_prefixes)
    ]
    for prefix in ddl_prefixes:
        assert any(query.startswith(prefix) for query in ddl), prefix
    assert all("pg_catalog" not in query for query in ddl)

    search_path_position = next(
        index
        for index, query in enumerate(raw.queries)
        if "set_config('search_path'" in query
    )
    first_create_table = next(
        index
        for index, query in enumerate(raw.queries)
        if query.startswith("CREATE TABLE")
    )
    assert search_path_position < first_create_table

    runtime_raw = _validated_runtime_raw()
    runtime = PostgresDatabase(_settings(), "e" * 64)
    monkeypatch.setattr(runtime, "_connect", lambda: runtime_raw)
    runtime.initialize()
    runtime_paths = [
        str(parameters[0])
        for query, parameters in zip(runtime_raw.queries, runtime_raw.parameters)
        if "set_config('search_path'" in query
    ]
    assert runtime_paths == ['pg_catalog, "hiresense"']


def test_missing_driver_is_not_reported_as_database_unavailability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A broken driver install must not masquerade as an unreachable DB."""
    monkeypatch.setitem(sys.modules, "psycopg", None)
    database = PostgresDatabase(_settings())

    with pytest.raises(ImportError):
        database._connect()


def test_connection_errors_stay_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import psycopg

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise psycopg.OperationalError(
            "connection failed for postgresql://user:secret@db.invalid/hire"
        )

    monkeypatch.setattr(psycopg, "connect", fail)
    database = PostgresDatabase(_settings())

    with pytest.raises(StorageConfigurationError) as excinfo:
        database._connect()

    message = str(excinfo.value)
    assert "Managed PostgreSQL is unavailable" in message
    assert "secret" not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize(
    ("driver_message", "expected"),
    [
        ("FATAL: password authentication failed", "Authentication rejected"),
        ("FATAL: database invalid does not exist", "Database not found"),
        ("channel binding required", "TLS channel binding failed"),
        ("certificate verify failed", "TLS verification failed"),
        ("could not translate host name", "DNS resolution failed"),
        ("connection timeout expired", "Connection timed out"),
        ("connection refused", "Network connection failed"),
        ("unexpected failure", "Check the private connection settings"),
    ],
)
def test_connection_failure_hint_is_actionable_and_redacted(
    monkeypatch: pytest.MonkeyPatch, driver_message: str, expected: str
) -> None:
    import psycopg

    secret_dsn = "postgresql://user:TEST_SECRET@db.invalid/hire"

    def fail(*args: Any, **kwargs: Any) -> Any:
        raise psycopg.OperationalError(f"{driver_message}: {secret_dsn}")

    monkeypatch.setattr(psycopg, "connect", fail)
    with pytest.raises(StorageConfigurationError) as excinfo:
        PostgresDatabase(_settings())._connect()

    message = str(excinfo.value)
    assert expected in message
    assert "TEST_SECRET" not in message
    assert secret_dsn not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize("rootcert", ["system", "/configured/custom-ca.pem", None])
def test_connection_preserves_verified_tls_and_explicit_ca(
    monkeypatch: pytest.MonkeyPatch, rootcert: str | None
) -> None:
    import certifi
    import psycopg

    captured = {}

    def connect(*args: Any, **kwargs: Any) -> Any:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(psycopg, "connect", connect)
    url = "postgresql://runtime:synthetic@db.invalid/hire?channel_binding=require"
    if rootcert is not None:
        url += "&sslrootcert=" + rootcert
    database = PostgresDatabase(PostgresConfig(url, "verify-full", "hiresense"))
    database._connect()

    assert captured["sslmode"] == "verify-full"
    assert captured["connect_timeout"] == 10
    if rootcert == "system":
        assert captured["sslrootcert"] == certifi.where()
    else:
        assert "sslrootcert" not in captured
