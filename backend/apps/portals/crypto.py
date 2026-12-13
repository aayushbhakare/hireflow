import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class PortalSessionSecurityError(Exception):
    pass


def _get_fernet() -> Fernet:
    configured = getattr(settings, "PORTAL_ENCRYPTION_KEY", "").strip()
    if configured:
        try:
            return Fernet(configured.encode("utf-8"))
        except (ValueError, TypeError) as exc:
            raise PortalSessionSecurityError("Invalid PORTAL_ENCRYPTION_KEY configuration.") from exc

    digest = hashlib.sha256(f"hireflow-portal-session:{settings.SECRET_KEY}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_session_payload(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return _get_fernet().encrypt(raw).decode("utf-8")


def decrypt_session_payload(token: str) -> dict:
    if not token:
        raise PortalSessionSecurityError("No encrypted session data is stored.")
    try:
        raw = _get_fernet().decrypt(token.encode("utf-8"))
        parsed = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, TypeError) as exc:
        raise PortalSessionSecurityError("Stored portal session could not be decrypted.") from exc
    if not isinstance(parsed, dict):
        raise PortalSessionSecurityError("Stored portal session format is invalid.")
    return parsed
