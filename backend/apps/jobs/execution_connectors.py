from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
from typing import Any, Callable
import urllib.parse

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.utils import timezone

from apps.portals.catalog import PORTAL_MAP
from apps.portals.crypto import PortalSessionSecurityError, decrypt_session_payload
from apps.portals.models import PortalConnection
from apps.portals.services import _session_expired

from .connectors.company_portal import _detect_board_provider
from .execution_auth import destination_matches_url, resolve_destination_connector_info
from .models import ApplicationExecution, CanonicalJob
from .network import SafeFetchError, UnsafeURLError, host_matches_domain, resolve_application_destination, safe_fetch_url, validate_public_https_url

logger = logging.getLogger(__name__)

DEFAULT_BROWSER_WORKER_TIMEOUT_SECONDS = 65


@dataclass(frozen=True)
class SubmissionCapabilities:
    key: str
    name: str
    support_level: str
    supports_form_inspection: bool
    supports_submission: bool
    supports_resume_upload: bool
    supports_multi_step: bool
    limitations: str = ""


def _read_stage_outcome(payload: dict[str, Any], *, default_when_untracked: bool = False) -> tuple[bool, str]:
    stage_path = str(payload.get("stage_file") or "").strip()
    if not stage_path:
        return default_when_untracked, ""
    try:
        data = json.loads(Path(stage_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict) or not data:
        return False, ""
    clicked = bool(data.get("submit_clicked")) or data.get("stage") in {
        "submit_initiated",
        "post_submit_completed",
    }
    return clicked, str(data.get("final_url") or "")[:500]


def _terminate_worker_process(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass


def run_browser_worker_subprocess(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute the isolated Playwright worker process cleanly via stdin/stdout JSON."""
    worker_python = getattr(settings, "BROWSER_WORKER_PYTHON", "")
    runner_path = Path(getattr(settings, "PROJECT_ROOT", Path(__file__).resolve().parents[3])) / "browser_worker" / "runner.py"
    if not worker_python or not Path(worker_python).is_file() or not runner_path.is_file():
        return {
            "submit_clicked": False,
            "execution_stage": "pre_submit",
            "error_category": "browser_unavailable",
            "error_message": "Playwright browser worker runtime is not available on this host.",
        }

    worker_env = dict(os.environ)
    stage_path = str(payload.get("stage_file") or "").strip()
    if stage_path:
        worker_env["TMPDIR"] = str(Path(stage_path).parent)

    try:
        proc = subprocess.Popen(
            [str(worker_python), str(runner_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            env=worker_env,
        )
    except OSError:
        return {
            "submit_clicked": False,
            "execution_stage": "pre_submit",
            "error_category": "browser_unavailable",
            "error_message": "Failed to launch isolated browser worker process.",
        }

    try:
        stdout, _ = proc.communicate(input=json.dumps(payload), timeout=DEFAULT_BROWSER_WORKER_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        _terminate_worker_process(proc)
        clicked, final_url = _read_stage_outcome(payload, default_when_untracked=(payload.get("mode") == "submit"))
        return {
            "submit_clicked": clicked,
            "execution_stage": "post_submit" if clicked else "pre_submit",
            "final_url": final_url,
            "error_category": "timeout",
            "error_message": "Browser worker subprocess exceeded maximum execution timeout.",
        }
    except SoftTimeLimitExceeded:
        _terminate_worker_process(proc)
        raise
    except Exception:
        _terminate_worker_process(proc)
        raise

    raw_out = (stdout or "").strip().splitlines()
    last_line = raw_out[-1] if raw_out else ""
    try:
        parsed = json.loads(last_line)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    clicked, final_url = _read_stage_outcome(payload, default_when_untracked=False)
    return {
        "submit_clicked": clicked,
        "execution_stage": "post_submit" if clicked else "pre_submit",
        "final_url": final_url,
        "error_category": "post_submit_crash" if clicked else "browser_crash",
        "error_message": f"Browser worker exited abnormally (code {proc.returncode}).",
    }


def resolve_submission_connection(user, job: CanonicalJob) -> PortalConnection | None:
    """Resolve only the PortalConnection governing the *destination* (never fail due to unrelated discovery portal)."""
    dest_source = (job.destination_source or "").strip().lower()
    if dest_source and dest_source in PORTAL_MAP:
        return PortalConnection.objects.filter(user=user, portal=dest_source).first()
    if job.destination_type == CanonicalJob.DEST_SAME_PORTAL and (job.primary_source or "").lower() in PORTAL_MAP:
        return PortalConnection.objects.filter(user=user, portal=job.primary_source.lower()).first()
    if job.destination_type in {CanonicalJob.DEST_EMPLOYER_CAREER, CanonicalJob.DEST_EXTERNAL_ATS}:
        conn = PortalConnection.objects.filter(user=user, portal="company_portal").first()
        if conn and conn.portal_url and job.application_url:
            conn_host = (urllib.parse.urlsplit(conn.portal_url).hostname or "").lower()
            target_host = (urllib.parse.urlsplit(job.application_url).hostname or "").lower()
            if conn_host and target_host and host_matches_domain(target_host, (conn_host,)):
                return conn
    return None


def check_portal_connection_health(
    connection: PortalConnection | None,
    *,
    expire_reason: str = "Portal session expired before execution. Reconnect required.",
) -> tuple[dict | None, str, str]:
    """Decrypt and check destination PortalConnection status without exposing secrets.

    Returns (decrypted_payload, error_code, error_message).
    """
    if connection is None:
        return None, "", ""
    if connection.status == PortalConnection.STATUS_EXPIRED:
        return None, "session_expired", f"{connection.portal.title()} session has expired. Reconnect before submitting."
    if connection.status == PortalConnection.STATUS_ERROR:
        return None, "session_expired", connection.status_message or f"{connection.portal.title()} connection requires attention."
    if not connection.encrypted_session_data:
        return None, "", ""
    try:
        payload = decrypt_session_payload(connection.encrypted_session_data)
    except PortalSessionSecurityError:
        return None, "session_expired", "Stored portal session could not be verified. Reconnect portal."

    if _session_expired(payload, connection.session_expires_at, timezone.now()):
        PortalConnection.objects.filter(pk=connection.pk).update(
            status=PortalConnection.STATUS_EXPIRED,
            last_verified_at=None,
            status_message=expire_reason,
            updated_at=timezone.now(),
        )
        return None, "session_expired", f"{connection.portal.title()} session has expired. Reconnect before submitting."
    return payload, "", ""


def _extract_destination_cookies(connection: PortalConnection | None, target_url: str) -> tuple[list[dict], list[str], str]:
    """Return (cookies, allowed_domains, session_error_code) cleanly without exposing cookie values."""
    payload, err_code, _ = check_portal_connection_health(connection)
    if err_code:
        return [], [], err_code
    if payload is None or connection is None:
        return [], [], ""

    meta = PORTAL_MAP.get(connection.portal, {})
    allowed = list(meta.get("allowed_domains") or ())
    if not allowed and connection.portal == "company_portal" and connection.portal_url:
        host = (urllib.parse.urlsplit(connection.portal_url).hostname or "").lower()
        if host:
            allowed = [host]
    target_host = (urllib.parse.urlsplit(target_url).hostname or "").lower()
    if not allowed or not target_host or not host_matches_domain(target_host, tuple(allowed)):
        return [], [], ""

    return list(payload.get("cookies") or []), allowed, ""


class BaseApplicationConnector:
    capabilities: SubmissionCapabilities

    def detect_destination(self, job: CanonicalJob, *, follow_redirects: bool = False) -> dict[str, Any]:
        target_url = (job.application_url or job.canonical_url or "").strip()
        validate_public_https_url(target_url)
        resolved = resolve_application_destination(
            job.canonical_url,
            target_url,
            source_key=job.primary_source,
            follow_redirects=follow_redirects,
        )
        final_url = resolved.get("application_url") or target_url
        if not final_url or not destination_matches_url(job, final_url):
            raise ValueError(
                f"Destination URL redirected unexpectedly away from verified target host ({final_url or 'unknown'})."
            )
        return resolved

    def check_job_availability(self, job: CanonicalJob) -> tuple[bool, str]:
        return True, ""

    def execute(
        self,
        job: CanonicalJob,
        *,
        bundle: dict[str, Any],
        resume_file_path: str = "",
        stage_file: str = "",
        connection: PortalConnection | None = None,
        mode: str = "submit",
        runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        target_url = (job.application_url or job.canonical_url or "").strip()
        try:
            resolved = self.detect_destination(job, follow_redirects=(runner is None))
            target_url = resolved.get("application_url") or target_url
        except UnsafeURLError as exc:
            return {"submit_clicked": False, "execution_stage": "pre_submit", "error_category": "destination_mismatch", "error_message": str(exc)}
        except ValueError as exc:
            return {"submit_clicked": False, "execution_stage": "pre_submit", "error_category": "destination_mismatch", "error_message": str(exc)}

        if mode == "submit":
            is_open, closed_msg = self.check_job_availability(job)
            if not is_open:
                return {
                    "submit_clicked": False,
                    "execution_stage": "pre_submit",
                    "error_category": "job_closed",
                    "error_message": closed_msg,
                    "final_url": target_url,
                }

        cookies, allowed_domains, sess_err = _extract_destination_cookies(connection, target_url)
        if sess_err:
            return {
                "submit_clicked": False,
                "execution_stage": "pre_submit",
                "error_category": sess_err,
                "error_message": "Connected portal session has expired. Reconnect before submitting.",
                "final_url": target_url,
            }

        target_host = (urllib.parse.urlsplit(target_url).hostname or "").strip().lower()
        allowed_target_domains = [target_host] if target_host else []
        if self.capabilities.key == "greenhouse" and "greenhouse.io" not in allowed_target_domains:
            allowed_target_domains.append("greenhouse.io")
        elif self.capabilities.key == "lever" and "lever.co" not in allowed_target_domains:
            allowed_target_domains.append("lever.co")

        worker_payload = {
            "mode": mode,
            "connector": self.capabilities.key,
            "target_url": target_url,
            "allowed_target_domains": allowed_target_domains,
            "fields": bundle.get("fields") or {},
            "answers": bundle.get("answers") or [],
            "custom_label_map": bundle.get("custom_label_map") or {},
            "resume_file_path": resume_file_path,
            "cookies": cookies,
            "allowed_cookie_domains": allowed_domains,
        }
        if stage_file:
            worker_payload["stage_file"] = stage_file
        exec_fn = runner or run_browser_worker_subprocess
        return exec_fn(worker_payload)

    def inspect_uncertain(
        self,
        job: CanonicalJob,
        *,
        connection: PortalConnection | None = None,
        runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return self.execute(
            job,
            bundle={"fields": {}, "answers": []},
            resume_file_path="",
            connection=connection,
            mode="inspect_uncertain",
            runner=runner,
        )


class GreenhouseSubmissionConnector(BaseApplicationConnector):
    capabilities = SubmissionCapabilities(
        key="greenhouse",
        name="Greenhouse",
        support_level=ApplicationExecution.SUPPORT_SUPPORTED,
        supports_form_inspection=True,
        supports_submission=True,
        supports_resume_upload=True,
        supports_multi_step=True,
        limitations="Public Greenhouse forms run in an isolated Chromium worker; CAPTCHA/email security verification pauses cleanly for user action.",
    )

    def check_job_availability(self, job: CanonicalJob) -> tuple[bool, str]:
        target_url = (job.application_url or job.canonical_url or "").strip()
        provider, slug, _ = _detect_board_provider(target_url)
        if provider != "greenhouse" or not slug:
            return True, ""
        # Extract numeric job token if present in /jobs/<id> or ?gh_jid=<id>
        parsed = urllib.parse.urlsplit(target_url)
        parts = [p for p in parsed.path.split("/") if p]
        job_token = ""
        if "jobs" in parts:
            idx = parts.index("jobs")
            if idx + 1 < len(parts):
                job_token = parts[idx + 1]
        if not job_token:
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("gh_jid"):
                job_token = qs["gh_jid"][0]
        if not job_token:
            return True, ""
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{urllib.parse.quote(slug, safe='')}/jobs/{urllib.parse.quote(job_token, safe='')}"
        try:
            safe_fetch_url(api_url)
            return True, ""
        except SafeFetchError as exc:
            if exc.status_code in {404, 410}:
                return False, "Greenhouse listing is closed or no longer accepting applications (HTTP 404)."
            return True, ""


class LeverSubmissionConnector(BaseApplicationConnector):
    capabilities = SubmissionCapabilities(
        key="lever",
        name="Lever",
        support_level=ApplicationExecution.SUPPORT_SUPPORTED,
        supports_form_inspection=True,
        supports_submission=True,
        supports_resume_upload=True,
        supports_multi_step=True,
        limitations="Public Lever forms run in an isolated Chromium worker; hCaptcha/anti-bot verification pauses cleanly for user intervention.",
    )

    def check_job_availability(self, job: CanonicalJob) -> tuple[bool, str]:
        target_url = (job.application_url or job.canonical_url or "").strip()
        provider, slug, region = _detect_board_provider(target_url)
        if provider != "lever" or not slug:
            return True, ""
        parsed = urllib.parse.urlsplit(target_url)
        parts = [p for p in parsed.path.split("/") if p]
        posting_id = ""
        if len(parts) >= 2:
            candidate = parts[1]
            if candidate not in {"apply"}:
                posting_id = candidate
        if not posting_id:
            return True, ""
        host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
        api_url = f"https://{host}/v0/postings/{urllib.parse.quote(slug, safe='')}/{urllib.parse.quote(posting_id, safe='')}"
        try:
            safe_fetch_url(api_url)
            return True, ""
        except SafeFetchError as exc:
            if exc.status_code in {404, 410}:
                return False, "Lever posting is closed or unavailable (HTTP 404)."
            return True, ""


class CompanyPortalSubmissionConnector(BaseApplicationConnector):
    capabilities = SubmissionCapabilities(
        key="company_portal",
        name="Company Career Portal",
        support_level=ApplicationExecution.SUPPORT_ASSISTED,
        supports_form_inspection=True,
        supports_submission=True,
        supports_resume_upload=True,
        supports_multi_step=True,
        limitations="Supports public HTML career forms with standard controls; pauses when login walls, CAPTCHA, or unfamiliar mandatory widgets appear.",
    )


class UnsupportedSubmissionConnector(BaseApplicationConnector):
    def __init__(self, key: str, reason: str):
        self._reason = reason
        self.capabilities = SubmissionCapabilities(
            key=key,
            name=key.title(),
            support_level=ApplicationExecution.SUPPORT_UNSUPPORTED,
            supports_form_inspection=False,
            supports_submission=False,
            supports_resume_upload=False,
            supports_multi_step=False,
            limitations=reason,
        )

    def execute(
        self,
        job: CanonicalJob,
        *,
        bundle: dict[str, Any],
        resume_file_path: str = "",
        stage_file: str = "",
        connection: PortalConnection | None = None,
        mode: str = "submit",
        runner: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return {
            "submit_clicked": False,
            "execution_stage": "pre_submit",
            "error_category": "unsupported_destination",
            "error_message": self._reason,
            "final_url": (job.application_url or job.canonical_url or "").strip(),
        }


def get_submission_connector(job: CanonicalJob) -> BaseApplicationConnector:
    info = resolve_destination_connector_info(job)
    key = info["connector"]
    if key == "greenhouse":
        return GreenhouseSubmissionConnector()
    if key == "lever":
        return LeverSubmissionConnector()
    if key == "company_portal":
        return CompanyPortalSubmissionConnector()
    return UnsupportedSubmissionConnector(key, info["reason"])
