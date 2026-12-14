from typing import Any

from .base import (
    BaseJobConnector,
    ConnectorCapabilities,
    DiscoveryPage,
    RawDiscoveredJob,
    UnsupportedConnectorError,
)


class UnsupportedPortalConnector(BaseJobConnector):
    def __init__(self, *, key: str, name: str, website_url: str, limitations: str):
        self.capabilities = ConnectorCapabilities(
            key=key,
            name=name,
            support_level="unsupported",
            automated_discovery=False,
            official_api=False,
            requires_auth=True,
            supports_pagination=False,
            supports_refresh=False,
            supports_custom_url=False,
            manual_fallback=True,
            website_url=website_url,
            limitations=limitations,
        )

    def validate_connection(self, user, *, connection=None, config: dict | None = None) -> tuple[str, str]:
        return "unsupported", self.capabilities.limitations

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


UNSUPPORTED_CONNECTORS: tuple[UnsupportedPortalConnector, ...] = (
    UnsupportedPortalConnector(
        key="wellfound",
        name="Wellfound",
        website_url="https://wellfound.com",
        limitations="Automated scraping is unsupported due to strict anti-bot controls and private login requirements. Use manual JD analysis.",
    ),
    UnsupportedPortalConnector(
        key="instahyre",
        name="Instahyre",
        website_url="https://www.instahyre.com",
        limitations="No documented public discovery API; login-gated curated portal automation is unsupported.",
    ),
    UnsupportedPortalConnector(
        key="linkedin",
        name="LinkedIn",
        website_url="https://www.linkedin.com",
        limitations="No open consumer job discovery API; automated scraping violates ToS and triggers MFA/CAPTCHA gates.",
    ),
    UnsupportedPortalConnector(
        key="indeed",
        name="Indeed",
        website_url="https://in.indeed.com",
        limitations="Public automated discovery is restricted behind Cloudflare/anti-bot checks and partner-only APIs.",
    ),
)
