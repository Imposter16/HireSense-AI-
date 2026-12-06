"""Google OIDC identity validation and per-session isolation."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

GOOGLE_ISSUERS = frozenset(
    {"https://accounts.google.com", "accounts.google.com"}
)
GOOGLE_CANONICAL_ISSUER = "https://accounts.google.com"
_AUTH_SETTINGS = (
    "client_id",
    "client_secret",
    "redirect_uri",
    "cookie_secret",
    "server_metadata_url",
)


@dataclass(frozen=True, slots=True)
class WorkspaceIdentity:
    """Verified Google issuer/subject pair and its non-reversible workspace ID."""

    issuer: str
    subject: str
    identity_key: str


def _claim(user: Any, name: str) -> Any:
    try:
        return user.get(name)
    except (AttributeError, TypeError):
        return getattr(user, name, None)


def _identity_from_claims(user: Any, *, logged_in: bool) -> WorkspaceIdentity | None:
    if not logged_in:
        return None

    issuer = _claim(user, "iss")
    subject = _claim(user, "sub")
    if (
        not isinstance(issuer, str)
        or issuer.strip() not in GOOGLE_ISSUERS
        or not isinstance(subject, str)
        or not subject.strip()
        or _claim(user, "email_verified") is not True
    ):
        return None

    normalized_subject = subject.strip()
    identity_material = (
        f"{GOOGLE_CANONICAL_ISSUER}\0{normalized_subject}".encode("utf-8")
    )
    return WorkspaceIdentity(
        issuer=GOOGLE_CANONICAL_ISSUER,
        subject=normalized_subject,
        identity_key=hashlib.sha256(identity_material).hexdigest(),
    )


def oidc_configuration_ready() -> bool:
    """Check Streamlit's standard Google OIDC settings without echoing values."""
    try:
        import streamlit as st

        settings = st.secrets.get("auth")
        if settings is None:
            return False
        if any(
            not isinstance(settings.get(name), str)
            or not settings.get(name).strip()
            for name in _AUTH_SETTINGS
        ):
            return False
        metadata_url = settings.get("server_metadata_url", "").strip()
        return metadata_url == (
            "https://accounts.google.com/.well-known/openid-configuration"
        )
    except Exception:  # noqa: BLE001 - missing auth settings fail closed
        return False


def current_identity() -> WorkspaceIdentity | None:
    """Return a verified Google identity from Streamlit's authenticated user."""
    try:
        import streamlit as st

        user = st.user
        logged_in = getattr(user, "is_logged_in", False) is True
    except Exception:  # noqa: BLE001 - unauthenticated outside Streamlit
        return None
    return _identity_from_claims(user, logged_in=logged_in)


def bind_session_identity(state: Any, identity_key: str) -> None:
    """Discard cached UI state whenever the authenticated subject changes."""
    if state.get("_hiresense_identity_key") == identity_key:
        return
    state.clear()
    state["_hiresense_identity_key"] = identity_key

