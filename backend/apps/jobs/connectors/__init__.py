from typing import Any

from .base import BaseJobConnector, UnsupportedConnectorError
from .company_portal import CompanyCareerConnector
from .naukri import NaukriConnector
from .remotive import RemotiveConnector
from .unsupported import UNSUPPORTED_CONNECTORS

CONNECTOR_REGISTRY: dict[str, BaseJobConnector] = {}


def register_connector(connector: BaseJobConnector) -> BaseJobConnector:
    CONNECTOR_REGISTRY[connector.key] = connector
    return connector


def get_connector(key: str) -> BaseJobConnector:
    if key not in CONNECTOR_REGISTRY:
        raise UnsupportedConnectorError(f"Unknown job discovery source '{key}'.")
    return CONNECTOR_REGISTRY[key]


def list_connectors() -> list[dict[str, Any]]:
    return [connector.get_capabilities() for connector in CONNECTOR_REGISTRY.values()]


register_connector(RemotiveConnector())
register_connector(CompanyCareerConnector())
register_connector(NaukriConnector())
for _unsupported in UNSUPPORTED_CONNECTORS:
    register_connector(_unsupported)
