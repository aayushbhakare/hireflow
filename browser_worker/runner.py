"""Isolated Playwright execution runner invoked via stdin/stdout JSON by background Celery tasks.

Never logs credentials or cookies, runs each task in an ephemeral incognito browser context,
and blocks private/loopback/non-HTTPS network targets in Chromium routes.
"""

import ipaddress
import json
import os
import sys
import urllib.parse

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

# Ensure sibling imports work whether invoked from repo root or browser_worker/.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from handlers import execute_connector_flow, record_stage  # noqa: E402

BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "metadata.google.internal", "metadata"}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".localdomain")


def _is_public_https_url(raw_url: str) -> bool:
    parsed = urllib.parse.urlsplit((raw_url or "").strip())
    if parsed.scheme.lower() != "https" or parsed.username or parsed.password:
        return False
    if parsed.port not in (None, 443):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in BLOCKED_HOSTS or any(host.endswith(sfx) for sfx in BLOCKED_SUFFIXES):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        return True
    return (
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
    )


def _domain_matches(cookie_domain: str, allowed_domains: list[str]) -> bool:
    if not allowed_domains:
        return False
    cleaned = cookie_domain.strip().lstrip(".").lower()
    if not cleaned:
        return False
    return any(cleaned == d or cleaned.endswith(f".{d}") for d in allowed_domains)


def run_payload(payload: dict) -> dict:
    target_url = str(payload.get("target_url") or "").strip()
    if not _is_public_https_url(target_url):
        return {
            "submit_clicked": False,
            "error_category": "destination_mismatch",
            "error_message": "Target URL failed HTTPS public-network check inside browser worker.",
        }

    timeout_ms = max(3000, min(60000, int(payload.get("timeout_ms") or 20000)))
    allowed_domains = [str(d).lower().strip() for d in (payload.get("allowed_cookie_domains") or []) if str(d).strip()]
    raw_cookies = payload.get("cookies") or []
    safe_cookies = [
        c
        for c in raw_cookies
        if isinstance(c, dict)
        and c.get("name")
        and c.get("value") is not None
        and c.get("domain")
        and _domain_matches(str(c["domain"]), allowed_domains)
    ]

    submitted_flag = {"clicked": False}
    try:
        record_stage(payload, "browser_opened", submit_clicked=False)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=False)
            context.set_default_timeout(timeout_ms)

            if safe_cookies:
                context.add_cookies(safe_cookies)

            def _route_guard(route):
                req_url = route.request.url
                if req_url == "about:blank" or req_url.startswith("data:") or _is_public_https_url(req_url):
                    route.continue_()
                else:
                    route.abort("accessdenied")

            context.route("**/*", _route_guard)
            page = context.new_page()

            response = page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
            resp_status = response.status if response else None
            record_stage(payload, "page_loaded", submit_clicked=False, final_url=page.url)

            if resp_status in {404, 410}:
                record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
                result = {
                    "connector": str(payload.get("connector") or ""),
                    "execution_stage": "pre_submit",
                    "submit_clicked": False,
                    "error_category": "job_closed",
                    "error_message": f"Destination listing returned HTTP {resp_status}.",
                    "final_url": page.url,
                    "http_status": resp_status,
                }
            elif resp_status in {401, 403}:
                record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
                result = {
                    "connector": str(payload.get("connector") or ""),
                    "execution_stage": "pre_submit",
                    "submit_clicked": False,
                    "error_category": "session_expired" if safe_cookies else "anti_bot_blocked",
                    "error_message": f"Destination rejected browser access (HTTP {resp_status}).",
                    "final_url": page.url,
                    "http_status": resp_status,
                }
            else:
                result = execute_connector_flow(
                    page,
                    payload,
                    response_status=resp_status,
                    stage_state=submitted_flag,
                )
                if result.get("submit_clicked"):
                    submitted_flag["clicked"] = True

            context.close()
            browser.close()
            return result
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


def main() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw or "{}")
    except Exception:
        print(json.dumps({"submit_clicked": False, "error_category": "browser_crash", "error_message": "Invalid worker payload."}))
        return 0

    result = run_payload(payload)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
