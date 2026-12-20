"""Isolated Playwright execution runner invoked via stdin/stdout JSON by background Celery tasks.

Never logs credentials or cookies, runs each task in an ephemeral incognito browser context,
and blocks private/loopback/non-HTTPS network targets in Chromium routes.
"""

import ipaddress
import json
import os
import socket
import sys
import urllib.parse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

# Ensure sibling imports work whether invoked from repo root or browser_worker/.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from handlers import _is_allowed_page_url, execute_connector_flow, record_stage  # noqa: E402

BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal", "metadata"}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".localdomain")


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


def _is_public_https_url(raw_url: str) -> bool:
    cleaned = (raw_url or "").strip()
    if not cleaned or any(ch in cleaned for ch in ("\x00", "\r", "\n")):
        return False
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or "%" in host or host in BLOCKED_HOSTS or any(host.endswith(sfx) for sfx in BLOCKED_SUFFIXES):
        return False
    if ":" not in host:
        try:
            packed = socket.inet_aton(host)
            return _is_public_ip(str(ipaddress.IPv4Address(packed)))
        except OSError:
            pass
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return True
    return _is_public_ip(host)


def _resolve_public_host_ips(hostname: str) -> list[str]:
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        return []
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return []
    ips: list[str] = []
    for info in infos:
        if not info[4]:
            continue
        addr = info[4][0]
        if not _is_public_ip(addr):
            return []
        if addr not in ips:
            ips.append(addr)
    return ips


def _safe_route_data_url(req_url: str) -> bool:
    low = req_url.lower()
    return req_url == "about:blank" or low.startswith("data:image/") or low.startswith("data:font/")


def _domain_matches(cookie_domain: str, allowed_domains: list[str]) -> bool:
    if not allowed_domains:
        return False
    cleaned = cookie_domain.strip().lstrip(".").lower()
    if not cleaned:
        return False
    return any(cleaned == d or cleaned.endswith(f".{d}") for d in allowed_domains)


def run_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        return {"submit_clicked": False, "error_category": "browser_crash", "error_message": "Invalid worker payload format."}

    target_url = str(payload.get("target_url") or "").strip()
    if not _is_public_https_url(target_url):
        return {
            "submit_clicked": False,
            "error_category": "destination_mismatch",
            "error_message": "Target URL failed HTTPS public-network check inside browser worker.",
        }

    target_host = (urllib.parse.urlsplit(target_url).hostname or "").strip().lower().rstrip(".")
    pinned_ips = _resolve_public_host_ips(target_host)
    if not pinned_ips:
        return {
            "submit_clicked": False,
            "execution_stage": "pre_submit",
            "error_category": "destination_mismatch",
            "error_message": "Target host could not be resolved to a safe public IP address.",
        }

    try:
        timeout_ms = max(3000, min(60000, int(payload.get("timeout_ms") or 20000)))
    except (TypeError, ValueError):
        timeout_ms = 20000

    allowed_cookie_domains = [
        str(d).lower().strip() for d in (payload.get("allowed_cookie_domains") or []) if str(d).strip()
    ]
    raw_cookies = payload.get("cookies") or []
    safe_cookies = []
    if isinstance(raw_cookies, list):
        for c in raw_cookies:
            if (
                isinstance(c, dict)
                and c.get("name")
                and c.get("value") is not None
                and c.get("domain")
                and _domain_matches(str(c["domain"]), allowed_cookie_domains)
            ):
                normalized = dict(c)
                normalized["name"] = str(c["name"])
                normalized["value"] = str(c["value"])
                normalized["domain"] = str(c["domain"])
                if not normalized.get("path") and not normalized.get("url"):
                    normalized["path"] = "/"
                safe_cookies.append(normalized)

    dns_cache: dict[str, bool] = {target_host: True}
    launch_args = [f"--host-resolver-rules=MAP {target_host} {pinned_ips[0]}"]

    submitted_flag = {"clicked": False}
    try:
        record_stage(payload, "browser_opened", submit_clicked=False)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=launch_args)
            context = None
            try:
                context = browser.new_context(accept_downloads=False)
                context.set_default_timeout(timeout_ms)

                if safe_cookies:
                    context.add_cookies(safe_cookies)

                def _route_guard(route):
                    req_url = route.request.url
                    if _safe_route_data_url(req_url):
                        route.continue_()
                        return
                    if not _is_public_https_url(req_url):
                        route.abort("accessdenied")
                        return
                    req_host = (urllib.parse.urlsplit(req_url).hostname or "").strip().lower().rstrip(".")
                    if req_host not in dns_cache:
                        dns_cache[req_host] = bool(_resolve_public_host_ips(req_host))
                    if dns_cache[req_host]:
                        route.continue_()
                    else:
                        route.abort("accessdenied")

                context.route("**/*", _route_guard)
                page = context.new_page()

                response = page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
                resp_status = response.status if response else None
                record_stage(payload, "page_loaded", submit_clicked=False, final_url=page.url)

                if not _is_public_https_url(page.url) or not _is_allowed_page_url(page.url, payload):
                    record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
                    return {
                        "connector": str(payload.get("connector") or ""),
                        "execution_stage": "pre_submit",
                        "submit_clicked": False,
                        "error_category": "destination_mismatch",
                        "error_message": "Navigation redirected to an unverified or unexpected destination host.",
                        "final_url": page.url,
                        "http_status": resp_status,
                    }

                if resp_status in {404, 410}:
                    record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
                    return {
                        "connector": str(payload.get("connector") or ""),
                        "execution_stage": "pre_submit",
                        "submit_clicked": False,
                        "error_category": "job_closed",
                        "error_message": f"Destination listing returned HTTP {resp_status}.",
                        "final_url": page.url,
                        "http_status": resp_status,
                    }
                if resp_status in {401, 403}:
                    record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
                    return {
                        "connector": str(payload.get("connector") or ""),
                        "execution_stage": "pre_submit",
                        "submit_clicked": False,
                        "error_category": "session_expired" if safe_cookies else "anti_bot_blocked",
                        "error_message": f"Destination rejected browser access (HTTP {resp_status}).",
                        "final_url": page.url,
                        "http_status": resp_status,
                    }
                result = execute_connector_flow(
                    page,
                    payload,
                    response_status=resp_status,
                    stage_state=submitted_flag,
                )
                if result.get("submit_clicked"):
                    submitted_flag["clicked"] = True
                return result
            finally:
                if context is not None:
                    try:
                        context.close()
                    except Exception:
                        pass
                try:
                    browser.close()
                except Exception:
                    pass
    except PlaywrightTimeoutError as exc:
        return {
            "connector": str(payload.get("connector") or ""),
            "execution_stage": "post_submit" if submitted_flag["clicked"] else "pre_submit",
            "submit_clicked": submitted_flag["clicked"],
            "error_category": "timeout",
            "error_message": f"Browser execution timed out: {str(exc)[:180]}",
        }
    except PlaywrightError as exc:
        return {
            "connector": str(payload.get("connector") or ""),
            "execution_stage": "post_submit" if submitted_flag["clicked"] else "pre_submit",
            "submit_clicked": submitted_flag["clicked"],
            "error_category": "post_submit_crash" if submitted_flag["clicked"] else "browser_crash",
            "error_message": f"Browser worker error: {str(exc)[:180]}",
        }
    except Exception as exc:
        return {
            "connector": str(payload.get("connector") or ""),
            "execution_stage": "post_submit" if submitted_flag["clicked"] else "pre_submit",
            "submit_clicked": submitted_flag["clicked"],
            "error_category": "post_submit_crash" if submitted_flag["clicked"] else "browser_crash",
            "error_message": f"Unexpected browser worker failure: {str(exc)[:160]}",
        }


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw or "{}")
    except Exception:
        print(json.dumps({"submit_clicked": False, "error_category": "browser_crash", "error_message": "Invalid worker payload."}))
        return 0

    if not isinstance(payload, dict):
        print(json.dumps({"submit_clicked": False, "error_category": "browser_crash", "error_message": "Worker payload must be a JSON object."}))
        return 0

    result = run_payload(payload)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
