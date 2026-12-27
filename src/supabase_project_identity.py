"""Fail-closed identity checks for the Supabase project used by runtime writers.

The project reference is not a credential. Never print the supplied URL or API key.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

_PROJECT_REF = re.compile(r"^[a-z0-9]{20}$")
_PROJECT_HOST_SUFFIX = ".supabase.co"


class SupabaseProjectIdentityError(RuntimeError):
    def __init__(self, status: str, expected_ref: str, actual_ref: str | None):
        self.status = status
        self.expected_ref = expected_ref
        self.actual_ref = actual_ref
        self.code = f"SUPABASE_PROJECT_IDENTITY_{status}"
        super().__init__(
            f"{self.code}: expected={expected_ref} actual={actual_ref or 'UNVERIFIABLE'}"
        )


def extract_supabase_project_ref(url: str) -> str | None:
    """Extract the project ref from the standard Supabase API hostname."""
    try:
        parsed = urlsplit(str(url).strip())
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or parsed.username or parsed.password:
            return None
        if parsed.port not in (None, 443):
            return None
    except ValueError:
        return None
    if not host.endswith(_PROJECT_HOST_SUFFIX):
        return None
    ref = host[: -len(_PROJECT_HOST_SUFFIX)]
    return ref if _PROJECT_REF.fullmatch(ref) else None


def validate_supabase_project_identity(
    url: str,
    expected_ref: str | None,
) -> dict[str, str | None]:
    """Validate the API URL against the explicitly expected project reference."""
    expected = str(expected_ref or "").strip().lower()
    actual = extract_supabase_project_ref(url)
    if not expected:
        return {
            "status": "NOT_CONFIGURED",
            "expected_ref": None,
            "actual_ref": actual,
        }
    if not _PROJECT_REF.fullmatch(expected):
        raise SupabaseProjectIdentityError("EXPECTED_REF_INVALID", expected, actual)
    if actual is None:
        raise SupabaseProjectIdentityError("UNVERIFIABLE", expected, None)
    if actual != expected:
        raise SupabaseProjectIdentityError("MISMATCH", expected, actual)
    return {
        "status": "MATCH",
        "expected_ref": expected,
        "actual_ref": actual,
    }
