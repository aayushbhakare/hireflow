import ipaddress
import socket
import urllib.parse
from typing import Any

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
}

BLOCKED_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".localdomain",
)

FORBIDDEN_SECRET_KEYS = {
    "password",
    "passwd",
    "secret",
    "pin",
    "security_answer",
}


class UnsafeURLError(ValueError):
    pass


def reject_forbidden_keys(
    data: Any,
    *,
    keys: set[str] | frozenset[str] = frozenset(FORBIDDEN_SECRET_KEYS),
    error_factory=None,
) -> None:
    if isinstance(data, dict):
        for key, value in data.items():
            if str(key).strip().lower() in keys:
                if error_factory is not None:
                    raise error_factory(key)
                raise ValueError(f"Forbidden secret key '{key}'.")
            reject_forbidden_keys(value, keys=keys, error_factory=error_factory)
    elif isinstance(data, list):
        for item in data:
            reject_forbidden_keys(item, keys=keys, error_factory=error_factory)


def host_matches_domain(hostname: str, domains: tuple[str, ...] | list[str]) -> bool:
    host = (hostname or "").strip().lstrip(".").lower()
    if not host or not domains:
        return False
    return any(host == dom or host.endswith(f".{dom}") for dom in domains)


def is_public_ip(ip_str: str) -> bool:
    cleaned = str(ip_str or "").strip()
    if not cleaned or "%" in cleaned:
        return False
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if getattr(ip_obj, "ipv4_mapped", None) is not None:
        return is_public_ip(str(ip_obj.ipv4_mapped))
    if getattr(ip_obj, "sixtofour", None) is not None:
        return is_public_ip(str(ip_obj.sixtofour))
    if getattr(ip_obj, "teredo", None) is not None:
        return False
    return (
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def _check_non_canonical_ipv4(hostname: str) -> str | None:
    """Detect decimal/hex/octal/short IPv4 literals (e.g. 2130706433, 0x7f000001, 127.1)."""
    if ":" in hostname:
        return None
    try:
        packed = socket.inet_aton(hostname)
    except OSError:
        return None
    return str(ipaddress.IPv4Address(packed))


def validate_public_https_url_syntax(raw_url: str) -> tuple[str, str, list[tuple[str, int]] | None]:
    """Validate URL syntax, port, embedded creds, blocked internal hosts, and IP literals without DNS I/O."""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        raise UnsafeURLError("URL is required.")
    if any(ch in cleaned for ch in ("\x00", "\r", "\n")):
        raise UnsafeURLError("URL contains invalid control characters.")

    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise UnsafeURLError("Only HTTPS URLs are permitted.")
    if parsed.username or parsed.password:
        raise UnsafeURLError("Embedded credentials are not permitted in URLs.")
    if parsed.port not in (None, 443):
        raise UnsafeURLError("Non-standard ports are not permitted.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname or "%" in hostname:
        raise UnsafeURLError("URL must contain a valid hostname.")
    if hostname in BLOCKED_HOSTNAMES or any(hostname.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        raise UnsafeURLError("Internal or loopback hostnames are not permitted.")

    canonical_v4 = _check_non_canonical_ipv4(hostname)
    if canonical_v4 is not None:
        if not is_public_ip(canonical_v4):
            raise UnsafeURLError("Non-public IP addresses are not permitted.")
        return cleaned, hostname, [(canonical_v4, socket.AF_INET)]

    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        return cleaned, hostname, None
    else:
        if not is_public_ip(hostname):
            raise UnsafeURLError("Non-public IP addresses are not permitted.")
        fam = socket.AF_INET6 if literal_ip.version == 6 else socket.AF_INET
        return cleaned, hostname, [(hostname, fam)]


def resolve_public_targets(
    raw_url: str,
    *,
    getaddrinfo_fn=None,
) -> tuple[str, str, list[tuple[str, int]]]:
    """Resolve and validate raw_url once, returning (cleaned_url, hostname, [(ip, family), ...])."""
    cleaned, hostname, literal_targets = validate_public_https_url_syntax(raw_url)
    if literal_targets is not None:
        return cleaned, hostname, literal_targets

    resolver = getaddrinfo_fn or socket.getaddrinfo
    try:
        infos = resolver(hostname, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeURLError(f"Hostname '{hostname}' could not be resolved safely.") from exc

    targets: list[tuple[str, int]] = []
    seen_ips: set[str] = set()
    for info in infos:
        if not info[4]:
            continue
        addr = info[4][0]
        if not is_public_ip(addr):
            raise UnsafeURLError("URL resolved to a non-public or restricted IP address.")
        if addr not in seen_ips:
            seen_ips.add(addr)
            targets.append((addr, info[0]))

    if not targets:
        raise UnsafeURLError("URL resolved to a non-public or restricted IP address.")

    return cleaned, hostname, targets


def validate_public_https_url(raw_url: str) -> str:
    """Validate that raw_url is a clean public HTTPS URL free of SSRF targets."""
    return resolve_public_targets(raw_url)[0]
