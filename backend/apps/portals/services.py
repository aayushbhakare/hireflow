from datetime import datetime, timezone as dt_timezone

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .catalog import PORTAL_MAP
from .crypto import PortalSessionSecurityError, decrypt_session_payload, encrypt_session_payload
from .models import PortalConnection

FORBIDDEN_SECRET_KEYS = {"password", "passwd", "secret", "pin", "security_answer"}


def reject_forbidden_secret_keys(data) -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            if str(key).strip().lower() in FORBIDDEN_SECRET_KEYS:
                raise ValidationError({"detail": "Portal passwords and raw credentials cannot be stored."})
            reject_forbidden_secret_keys(value)
    elif isinstance(data, list):
        for item in data:
            reject_forbidden_secret_keys(item)


def _domain_matches(cookie_domain: str, allowed_domains: tuple[str, ...]) -> bool:
    if not allowed_domains:
        return True
    cleaned = cookie_domain.strip().lstrip(".").lower()
    if not cleaned:
        return False
    return any(cleaned == d or cleaned.endswith(f".{d}") for d in allowed_domains)


def validate_session_bundle(portal_key: str, payload: dict) -> datetime | None:
    if not isinstance(payload, dict):
        raise ValidationError({"cookies": "Session state must be a JSON object."})
    reject_forbidden_secret_keys(payload)

    cookies = payload.get("cookies")
    if not isinstance(cookies, list) or not cookies:
        raise ValidationError({"cookies": "Session state must include at least one cookie entry."})
    if len(cookies) > 200:
        raise ValidationError({"cookies": "Session cookie count exceeds supported limit."})

    allowed_domains = PORTAL_MAP[portal_key]["allowed_domains"]
    domain_matched = not allowed_domains
    earliest_expiry: datetime | None = None

    for cookie in cookies:
        if not isinstance(cookie, dict):
            raise ValidationError({"cookies": "Each cookie entry must be an object."})
        name = str(cookie.get("name") or "").strip()
        value = cookie.get("value")
        domain = str(cookie.get("domain") or "").strip()
        if not name or value is None or not domain:
            raise ValidationError({"cookies": "Each cookie requires 'name', 'value', and 'domain'."})
        if any(ch in f"{name}{value}{domain}" for ch in ("\r", "\n", "\x00")):
            raise ValidationError({"cookies": "Cookie fields contain invalid control characters."})
        if _domain_matches(domain, allowed_domains):
            domain_matched = True

        expires = cookie.get("expires")
        if expires is not None and not isinstance(expires, bool) and isinstance(expires, (int, float)) and expires > 0:
            exp_dt = datetime.fromtimestamp(float(expires), tz=dt_timezone.utc)
            if earliest_expiry is None or exp_dt < earliest_expiry:
                earliest_expiry = exp_dt

    if not domain_matched:
        raise ValidationError({"cookies": f"Session cookies do not match the {PORTAL_MAP[portal_key]['name']} domain."})

    origins = payload.get("origins", [])
    if not isinstance(origins, list):
        raise ValidationError({"origins": "Session origins must be a list."})

    return earliest_expiry


@transaction.atomic
def initiate_portal_connection(connection: PortalConnection) -> PortalConnection:
    connection.status = PortalConnection.STATUS_PENDING_LOGIN
    connection.encrypted_session_data = ""
    connection.session_expires_at = None
    connection.last_verified_at = None
    connection.status_message = (
        "Connection initiated. Complete user-assisted browser login and verify session before automation."
    )
    connection.save()
    return connection


@transaction.atomic
def attach_encrypted_session(connection: PortalConnection, payload: dict) -> PortalConnection:
    expires_at = validate_session_bundle(connection.portal, payload)
    clean_payload = {
        "cookies": payload["cookies"],
        "origins": payload.get("origins", []),
    }
    connection.encrypted_session_data = encrypt_session_payload(clean_payload)
    connection.session_expires_at = expires_at
    connection.last_verified_at = None
    connection.status = PortalConnection.STATUS_PENDING_LOGIN
    connection.status_message = "Encrypted session stored. Awaiting portal session verification."
    connection.save()
    return connection


@transaction.atomic
def disconnect_portal_connection(connection: PortalConnection) -> PortalConnection:
    connection.status = PortalConnection.STATUS_DISCONNECTED
    connection.encrypted_session_data = ""
    connection.session_expires_at = None
    connection.last_verified_at = None
    connection.status_message = "Disconnected by user. Stored session cleared."
    connection.save()
    return connection


def _session_expired(payload: dict, stored_expiry: datetime | None, now: datetime) -> bool:
    if stored_expiry is not None and stored_expiry <= now:
        return True
    now_ts = now.timestamp()
    for cookie in payload.get("cookies", []):
        expires = cookie.get("expires")
        if isinstance(expires, (int, float)) and not isinstance(expires, bool) and 0 < expires <= now_ts:
            return True
    return False


@transaction.atomic
def check_portal_connection(connection: PortalConnection, *, verifier=None) -> PortalConnection:
    now = timezone.now()
    connection.last_checked_at = now

    if connection.status == PortalConnection.STATUS_DISCONNECTED or not connection.encrypted_session_data:
        if connection.status != PortalConnection.STATUS_DISCONNECTED:
            connection.status = PortalConnection.STATUS_PENDING_LOGIN
            connection.status_message = "No stored browser session to verify yet. User login is required."
        connection.last_verified_at = None
        connection.save()
        return connection

    try:
        payload = decrypt_session_payload(connection.encrypted_session_data)
    except PortalSessionSecurityError:
        connection.encrypted_session_data = ""
        connection.session_expires_at = None
        connection.last_verified_at = None
        connection.status = PortalConnection.STATUS_ERROR
        connection.status_message = "Stored session could not be decrypted. Reconnect required."
        connection.save()
        return connection

    if _session_expired(payload, connection.session_expires_at, now):
        connection.status = PortalConnection.STATUS_EXPIRED
        connection.last_verified_at = None
        connection.status_message = "Stored portal session has expired. Reconnect to refresh access."
        connection.save()
        return connection

    if verifier is None:
        connection.status = PortalConnection.STATUS_PENDING_LOGIN
        connection.last_verified_at = None
        connection.status_message = (
            "Encrypted session is present and unexpired, awaiting live portal connector verification."
        )
        connection.save()
        return connection

    if verifier(connection.portal, payload):
        connection.status = PortalConnection.STATUS_CONNECTED
        connection.last_verified_at = now
        connection.status_message = "Session verified successfully."
    else:
        connection.status = PortalConnection.STATUS_EXPIRED
        connection.last_verified_at = None
        connection.status_message = "Portal rejected the stored session. Reconnect required."
    connection.save()
    return connection
