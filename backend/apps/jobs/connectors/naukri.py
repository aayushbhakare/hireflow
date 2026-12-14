from typing import Any

from django.utils import timezone

from apps.portals.crypto import PortalSessionSecurityError, decrypt_session_payload
from apps.portals.models import PortalConnection
from apps.portals.services import _session_expired

from .base import (
    AuthenticationRequiredError,
    BaseJobConnector,
    ConnectorCapabilities,
    DiscoveryPage,
    RawDiscoveredJob,
    SessionExpiredError,
    UnsupportedConnectorError,
)


def _mark_connection_expired(connection: PortalConnection, message: str) -> None:
    if connection is None:
        return
    connection.status = PortalConnection.STATUS_EXPIRED
    connection.last_verified_at = None
    connection.last_checked_at = timezone.now()
    connection.status_message = message[:255]
    connection.save(update_fields=["status", "last_verified_at", "last_checked_at", "status_message", "updated_at"])


class NaukriConnector(BaseJobConnector):
    capabilities = ConnectorCapabilities(
        key="naukri",
        name="Naukri",
        support_level="session_assisted",
        automated_discovery=False,
        official_api=False,
        requires_auth=True,
        supports_pagination=False,
        supports_refresh=False,
        supports_custom_url=False,
        manual_fallback=True,
        website_url="https://www.naukri.com",
        limitations=(
            "User-assisted session management only. Naukri provides no official public job API "
            "and Terms of Service prohibit automated crawling; inspect listings directly in your browser and paste JDs into JD Analysis."
        ),
    )

    def _decrypt_valid_cookies(self, connection: PortalConnection | None) -> list[dict]:
        if connection is None or connection.status in {
            PortalConnection.STATUS_DISCONNECTED,
            PortalConnection.STATUS_NOT_CONNECTED,
        }:
            raise AuthenticationRequiredError("Connect your user-assisted Naukri session in Portals.")
        if connection.status == PortalConnection.STATUS_EXPIRED:
            raise SessionExpiredError("Naukri session has expired. Reconnect in Portals.")
        if not connection.encrypted_session_data:
            raise AuthenticationRequiredError("No encrypted Naukri session data is stored.")

        try:
            payload = decrypt_session_payload(connection.encrypted_session_data)
        except PortalSessionSecurityError as exc:
            _mark_connection_expired(connection, "Stored Naukri session could not be decrypted. Reconnect required.")
            raise SessionExpiredError("Stored Naukri session could not be decrypted. Reconnect required.") from exc

        if _session_expired(payload, connection.session_expires_at, timezone.now()):
            _mark_connection_expired(connection, "Naukri session expired during check. Reconnect required.")
            raise SessionExpiredError("Naukri session has expired. Reconnect required.")

        return list(payload.get("cookies") or [])

    def validate_connection(self, user, *, connection=None, config: dict | None = None) -> tuple[str, str]:
        try:
            self._decrypt_valid_cookies(connection)
        except AuthenticationRequiredError as exc:
            return "authentication_required", str(exc)
        except SessionExpiredError as exc:
            return "session_expired", str(exc)

        if connection.status == PortalConnection.STATUS_CONNECTED:
            return "connected", "User-assisted Naukri session encrypted and valid; automated crawling disabled by policy."
        return "authentication_required", "Encrypted session stored; verify user-assisted status in Portals."

    def discover_jobs(
        self,
        criteria: dict[str, Any],
        *,
        connection=None,
        config: dict | None = None,
        page: int = 1,
        cursor: str | None = None,
    ) -> DiscoveryPage:
        raise UnsupportedConnectorError(self.capabilities.limitations)

    def get_job_details(self, external_id: str, listing_url: str, *, connection=None) -> RawDiscoveredJob:
        raise UnsupportedConnectorError(self.capabilities.limitations)
