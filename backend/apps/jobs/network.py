from dataclasses import dataclass, field
import http.client
import ipaddress
import logging
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

from django.utils import timezone

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 10
MAX_REDIRECT_HOPS = 5
MAX_RESPONSE_BYTES = 2 * 1024 * 1024

TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "referer",
    "referrer",
    "source",
    "src",
    "gh_src",
    "lever-source",
    "trk",
    "trkcampaign",
    "trackingid",
}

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

SOURCE_PORTAL_DOMAINS: dict[str, tuple[str, ...]] = {
    "remotive": ("remotive.com",),
    "naukri": ("naukri.com",),
    "wellfound": ("wellfound.com",),
    "instahyre": ("instahyre.com",),
    "linkedin": ("linkedin.com",),
    "indeed": ("indeed.com",),
}

ATS_DOMAIN_MAP: tuple[tuple[str, str, str], ...] = (
    ("greenhouse.io", "greenhouse", "company_portal"),
    ("lever.co", "lever", "company_portal"),
    ("ashbyhq.com", "ashby", ""),
    ("myworkdayjobs.com", "workday", ""),
    ("smartrecruiters.com", "smartrecruiters", ""),
    ("icims.com", "icims", ""),
    ("workable.com", "workable", ""),
    ("breezy.hr", "breezy", ""),
)


class UnsafeURLError(ValueError):
    pass


class SafeFetchError(Exception):
    def __init__(self, message: str, *, category: str = "fetch_error", status_code: int | None = None, url: str = ""):
        super().__init__(message)
        self.category = category
        self.status_code = status_code
        self.url = url


@dataclass(frozen=True)
class SafeHTTPResponse:
    url: str
    final_url: str
    status_code: int
    headers: dict[str, str]
    body: bytes
    redirect_chain: list[str] = field(default_factory=list)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _is_public_ip(ip_str: str) -> bool:
    cleaned = str(ip_str or "").strip()
    if not cleaned or "%" in cleaned:
        return False
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if getattr(ip_obj, "ipv4_mapped", None) is not None:
        return _is_public_ip(str(ip_obj.ipv4_mapped))
    if getattr(ip_obj, "sixtofour", None) is not None:
        return _is_public_ip(str(ip_obj.sixtofour))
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


def _resolve_public_targets(raw_url: str) -> tuple[str, str, list[tuple[str, int]]]:
    """Resolve and validate raw_url once, returning (cleaned_url, hostname, [(ip, family), ...])."""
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

    # Reject literal private/loopback/metadata IP addresses immediately.
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not _is_public_ip(hostname):
            raise UnsafeURLError("Non-public IP addresses are not permitted.")
        fam = socket.AF_INET6 if literal_ip.version == 6 else socket.AF_INET
        return cleaned, hostname, [(hostname, fam)]

    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeURLError(f"Hostname '{hostname}' could not be resolved safely.") from exc

    targets: list[tuple[str, int]] = []
    seen_ips: set[str] = set()
    for info in infos:
        if not info[4]:
            continue
        addr = info[4][0]
        if not _is_public_ip(addr):
            raise UnsafeURLError("URL resolved to a non-public or restricted IP address.")
        if addr not in seen_ips:
            seen_ips.add(addr)
            targets.append((addr, info[0]))

    if not targets:
        raise UnsafeURLError("URL resolved to a non-public or restricted IP address.")

    return cleaned, hostname, targets


def validate_public_https_url(raw_url: str) -> str:
    """Validate that raw_url is a clean public HTTPS URL free of SSRF targets."""
    return _resolve_public_targets(raw_url)[0]


def canonicalize_url(raw_url: str) -> str:
    """Normalize scheme, host, tracking query parameters, and trailing slash."""
    cleaned = str(raw_url or "").strip()
    if not cleaned:
        return ""
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = parsed.scheme.lower() or "https"
    netloc = (parsed.hostname or "").lower()
    if not netloc:
        return cleaned[:500]
    if parsed.port and not ((scheme == "https" and parsed.port == 443) or (scheme == "http" and parsed.port == 80)):
        netloc = f"{netloc}:{parsed.port}"

    params = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    params.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urllib.parse.urlencode(params)
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))[:500]


def host_matches_domain(hostname: str, domains: tuple[str, ...]) -> bool:
    host = (hostname or "").strip().lstrip(".").lower()
    if not host:
        return False
    return any(host == dom or host.endswith(f".{dom}") for dom in domains)


def _cookie_header_for_host(
    cookies: list[dict] | None,
    hostname: str,
    now_ts: float,
    *,
    allowed_cookie_domains: tuple[str, ...] = (),
) -> str:
    if not cookies or not hostname:
        return ""
    pairs = []
    for entry in cookies:
        if not isinstance(entry, dict):
            continue
        domain = str(entry.get("domain") or "").strip().lstrip(".").lower()
        name = str(entry.get("name") or "").strip()
        value = entry.get("value")
        expires = entry.get("expires")
        if not domain or not name or value is None:
            continue
        val_str = str(value)
        if any(ch in f"{name}{val_str}{domain}" for ch in ("\r", "\n", "\x00")):
            continue
        if isinstance(expires, (int, float)) and not isinstance(expires, bool) and 0 < expires <= now_ts:
            continue
        if allowed_cookie_domains and not host_matches_domain(domain, allowed_cookie_domains):
            continue
        if hostname == domain or hostname.endswith(f".{domain}"):
            pairs.append(f"{name}={val_str}")
    return "; ".join(pairs)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port=None, *, pinned_targets: dict[str, list[tuple[str, int]]], **kwargs):
        self._pinned_targets = pinned_targets
        super().__init__(host, port=port, **kwargs)

    def connect(self):
        host_key = (self.host or "").strip().lower().rstrip(".")
        targets = self._pinned_targets.get(host_key)
        if not targets:
            raise UnsafeURLError(f"Refused unpinned HTTPS connection to '{self.host}'.")

        last_err: OSError | None = None
        for ip_addr, family in targets:
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            try:
                sock.connect((ip_addr, self.port))
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except OSError as exc:
                sock.close()
                last_err = exc
        if last_err is not None:
            raise last_err


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_targets: dict[str, list[tuple[str, int]]]):
        super().__init__(context=ssl.create_default_context())
        self._pinned_targets = pinned_targets

    def https_open(self, req):
        return self.do_open(
            lambda host, **kwargs: _PinnedHTTPSConnection(
                host,
                pinned_targets=self._pinned_targets,
                context=self._context,
                **kwargs,
            ),
            req,
        )


def safe_fetch_url(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    cookies: list[dict] | None = None,
    method: str = "GET",
    timeout: int = REQUEST_TIMEOUT_SECONDS,
    max_bytes: int = MAX_RESPONSE_BYTES,
    allowed_cookie_domains: tuple[str, ...] = (),
) -> SafeHTTPResponse:
    """Fetch an external HTTPS URL while enforcing pinned-IP SSRF checks on every redirect hop."""
    pinned_targets: dict[str, list[tuple[str, int]]] = {}
    current_url, host, targets = _resolve_public_targets(url)
    pinned_targets[host] = targets

    opener = urllib.request.build_opener(_NoRedirectHandler(), _PinnedHTTPSHandler(pinned_targets))
    redirect_chain: list[str] = [canonicalize_url(current_url)]
    now_ts = timezone.now().timestamp()

    for _hop in range(MAX_REDIRECT_HOPS + 1):
        if _hop > 0:
            current_url, host, targets = _resolve_public_targets(current_url)
            pinned_targets[host] = targets
        req_headers = {"User-Agent": "HireFlow-Discovery/1.0"}
        if headers:
            req_headers.update(headers)
        if cookies and (not allowed_cookie_domains or host_matches_domain(host, allowed_cookie_domains)):
            cookie_hdr = _cookie_header_for_host(
                cookies,
                host,
                now_ts,
                allowed_cookie_domains=allowed_cookie_domains,
            )
            if cookie_hdr:
                req_headers["Cookie"] = cookie_hdr

        request = urllib.request.Request(current_url, headers=req_headers, method=method)
        try:
            with opener.open(request, timeout=timeout) as resp:
                body = resp.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise SafeFetchError("Remote response exceeded size limit.", category="response_too_large", url=current_url)
                resp_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                return SafeHTTPResponse(
                    url=url,
                    final_url=canonicalize_url(current_url),
                    status_code=getattr(resp, "status", 200),
                    headers=resp_headers,
                    body=body,
                    redirect_chain=redirect_chain,
                )
        except urllib.error.HTTPError as exc:
            if exc.code in {301, 302, 303, 307, 308}:
                location = exc.headers.get("Location") if exc.headers else None
                if not location:
                    raise SafeFetchError("Redirect response lacked a Location header.", category="invalid_redirect", status_code=exc.code, url=current_url) from exc
                next_url = urllib.parse.urljoin(current_url, location)
                validate_public_https_url(next_url)
                canonical_next = canonicalize_url(next_url)
                redirect_chain.append(canonical_next)
                current_url = next_url
                continue
            if exc.code == 429:
                raise SafeFetchError("Source rate limit exceeded.", category="rate_limit", status_code=429, url=current_url) from exc
            if exc.code in {401, 403}:
                raise SafeFetchError("Source rejected access or session.", category="access_denied", status_code=exc.code, url=current_url) from exc
            raise SafeFetchError(f"HTTP error {exc.code} from source.", category="http_error", status_code=exc.code, url=current_url) from exc
        except (TimeoutError, socket.timeout) as exc:
            raise SafeFetchError("Source request timed out.", category="timeout", url=current_url) from exc
        except urllib.error.URLError as exc:
            raise SafeFetchError("Network error contacting source.", category="network_error", url=current_url) from exc

    raise SafeFetchError("Too many HTTP redirects.", category="too_many_redirects", url=url)


def _classify_destination_host(host: str, *, source_key: str) -> tuple[str, str, str]:
    portal_domains = SOURCE_PORTAL_DOMAINS.get(source_key, ())
    if portal_domains and host_matches_domain(host, portal_domains):
        return "same_portal", source_key, source_key
    for suffix, ats_name, connector_key in ATS_DOMAIN_MAP:
        if host_matches_domain(host, (suffix,)):
            return "external_ats", ats_name, connector_key
    return "employer_career_page", host, "company_portal"


def resolve_application_destination(
    listing_url: str,
    application_url: str = "",
    *,
    source_key: str,
    follow_redirects: bool = False,
) -> dict:
    """Resolve and classify application destination separately from discovery source without submitting anything."""
    raw_target = (application_url or listing_url or "").strip()
    if not raw_target:
        return {
            "application_url": "",
            "destination_type": "unknown",
            "destination_source": "",
            "destination_connector": "",
            "redirect_chain": [],
            "verified_at": None,
        }

    try:
        validated = validate_public_https_url(raw_target)
    except UnsafeURLError:
        return {
            "application_url": "",
            "destination_type": "unknown",
            "destination_source": "",
            "destination_connector": "",
            "redirect_chain": [],
            "verified_at": None,
        }

    canonical_target = canonicalize_url(validated)
    redirect_chain = [canonical_target]
    verified_at = None

    if follow_redirects:
        try:
            resp = safe_fetch_url(validated, method="HEAD", max_bytes=65_536)
            canonical_target = resp.final_url
            redirect_chain = resp.redirect_chain
            verified_at = timezone.now()
        except SafeFetchError as exc:
            if exc.status_code == 405:
                try:
                    resp = safe_fetch_url(validated, method="GET", headers={"Range": "bytes=0-1024"}, max_bytes=65_536)
                    canonical_target = resp.final_url
                    redirect_chain = resp.redirect_chain
                    verified_at = timezone.now()
                except (SafeFetchError, UnsafeURLError):
                    pass
        except UnsafeURLError:
            return {
                "application_url": "",
                "destination_type": "unknown",
                "destination_source": "",
                "destination_connector": "",
                "redirect_chain": [],
                "verified_at": None,
            }

    host = (urllib.parse.urlsplit(canonical_target).hostname or "").lower()
    dest_type, dest_source, dest_connector = _classify_destination_host(host, source_key=source_key)
    return {
        "application_url": canonical_target,
        "destination_type": dest_type,
        "destination_source": dest_source[:64],
        "destination_connector": dest_connector[:32],
        "redirect_chain": redirect_chain[:10],
        "verified_at": verified_at,
    }
