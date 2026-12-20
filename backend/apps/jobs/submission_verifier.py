import re
from typing import Any
import urllib.parse

from django.utils import timezone

from .models import ApplicationExecution

STRONG_CONFIRMATION_PATTERNS = (
    re.compile(r"\bthank you for applying\b", re.IGNORECASE),
    re.compile(r"\bthanks for applying\b", re.IGNORECASE),
    re.compile(r"\byour application (?:has been |was )?(?:submitted|received)\b", re.IGNORECASE),
    re.compile(r"\bapplication (?:has been )?submitted\b", re.IGNORECASE),
    re.compile(r"\bwe(?:'ve| have) received your application\b", re.IGNORECASE),
    re.compile(r"\bapplication received\b", re.IGNORECASE),
    re.compile(r"\bsuccessfully applied\b", re.IGNORECASE),
    re.compile(r"\bapplication confirmation\b", re.IGNORECASE),
)

ALREADY_APPLIED_PATTERNS = (
    re.compile(r"\byou(?:'ve| have) already applied\b", re.IGNORECASE),
    re.compile(r"\balready applied (?:for|to) this (?:position|role|job)\b", re.IGNORECASE),
    re.compile(r"\bapplication already submitted\b", re.IGNORECASE),
)

CONFIRMATION_URL_RE = re.compile(
    r"(?:/confirmation|/thank[-_]?you|/thanks|/application[-_]?submitted|[?&]confirmation=)",
    re.IGNORECASE,
)

CONFIRMATION_REF_RE = re.compile(
    r"(?<!job\s)(?<!position\s)(?<!posting\s)(?<!req\s)(?<!requisition\s)"
    r"\b(?:confirmation|reference|application)\s*(?:id|no\.?|number|code|#)\s*[:#-]?\s*"
    r"((?=[A-Z0-9\-]{3,32}\b)(?=.*\d)[A-Z0-9][A-Z0-9\-]{2,31})\b",
    re.IGNORECASE,
)
REF_STOPWORDS = {"REQUIRED", "NONE", "NULL", "ERROR", "FAILED", "PENDING", "UNKNOWN", "OPEN", "CLOSED"}

VALIDATION_ERROR_PATTERNS = (
    re.compile(r"\bplease fix (?:the |these )?errors?\b", re.IGNORECASE),
    re.compile(r"\b(?:this|mandatory|required) field(?:s)? (?:is|are) required\b", re.IGNORECASE),
    re.compile(r"\bunable to submit\b", re.IGNORECASE),
    re.compile(r"\bsubmission failed\b", re.IGNORECASE),
    re.compile(r"\binvalid input\b", re.IGNORECASE),
)

CLOSED_LISTING_PATTERNS = (
    re.compile(r"\bposition (?:has been |is )?closed\b", re.IGNORECASE),
    re.compile(r"\bno longer accepting applications\b", re.IGNORECASE),
    re.compile(r"\bjob (?:is )?(?:closed|expired|unavailable)\b", re.IGNORECASE),
)

AMBIGUOUS_SERVER_ERROR_PATTERNS = (
    re.compile(r"\bsomething went wrong\b", re.IGNORECASE),
    re.compile(r"\binternal server error\b", re.IGNORECASE),
    re.compile(r"\bservice temporarily unavailable\b", re.IGNORECASE),
)

LOGIN_URL_RE = re.compile(r"(?:/login|/signin|/sign-in|/auth(?:/|$)|/sso(?:/|$)|/oauth)", re.IGNORECASE)
LOGIN_TEXT_RE = re.compile(
    r"\b(sign in to (?:your )?account|log in to continue|please log in|enter your password|session timed out)\b",
    re.IGNORECASE,
)
DASHBOARD_URL_RE = re.compile(r"(?:/dashboard(?:/|$)|/portal/home|/candidate/home|/candidate/dashboard|/my-account)", re.IGNORECASE)
DASHBOARD_TEXT_RE = re.compile(r"\b(welcome to your dashboard|candidate dashboard|account overview|my applications dashboard)\b", re.IGNORECASE)
UNRELATED_SUCCESS_RE = re.compile(
    r"\b(preferences saved|profile updated|settings updated|subscribed successfully|email verified|account created|password updated)\b",
    re.IGNORECASE,
)
APPLICATION_CONTEXT_RE = re.compile(r"\b(application|applying|applied|submitted|received|confirmation)\b", re.IGNORECASE)

SECURITY_GATE_REASONS = {
    "captcha_required",
    "mfa_required",
    "anti_bot_blocked",
    "login_required",
    "session_expired",
}

EMAIL_MASK_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_MASK_RE = re.compile(r"(?:\+?\d[\d\s\-().]{7,}\d)")
TOKEN_MASK_RE = re.compile(
    r"\b(?:Bearer\s+\S+|Basic\s+\S+|(?:sessionid|csrftoken|li_at|naukri\w*|jsessionid|connect\.sid|"
    r"auth_token|access_token|refresh_token|id_token|session_token|token)=[^\s;&\"']+)",
    re.IGNORECASE,
)
SENSITIVE_QUERY_KEYS = {
    "token",
    "code",
    "auth",
    "session",
    "sessionid",
    "sig",
    "signature",
    "key",
    "secret",
    "password",
    "email",
}


def sanitize_evidence_text(raw_text: str, *, max_len: int = 400) -> str:
    cleaned = " ".join((raw_text or "").split())
    cleaned = EMAIL_MASK_RE.sub("[redacted-email]", cleaned)
    cleaned = TOKEN_MASK_RE.sub("[redacted-token]", cleaned)
    cleaned = PHONE_MASK_RE.sub("[redacted-phone]", cleaned)
    return cleaned[:max_len]


def sanitize_evidence_url(raw_url: str, *, max_len: int = 500) -> str:
    raw = " ".join(str(raw_url or "").split())
    if not raw:
        return ""
    try:
        parsed = urllib.parse.urlsplit(raw)
        host = parsed.hostname or ""
        netloc = f"[{host}]" if ":" in host else host
        if parsed.port:
            netloc = f"{netloc}:{parsed.port}"
        redacted_qs: list[tuple[str, str]] = []
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True):
            if any(tok in k.lower() for tok in SENSITIVE_QUERY_KEYS):
                redacted_qs.append((k, "[redacted]"))
            else:
                redacted_qs.append((k, sanitize_evidence_text(v, max_len=200)))
        path = EMAIL_MASK_RE.sub("[redacted-email]", parsed.path)
        query = urllib.parse.urlencode(redacted_qs)
        return urllib.parse.urlunsplit((parsed.scheme, netloc, path, query, ""))[:max_len]
    except ValueError:
        return sanitize_evidence_text(raw, max_len=max_len)


def extract_confirmation_reference(text: str) -> str:
    match = CONFIRMATION_REF_RE.search(text or "")
    if not match:
        return ""
    candidate = match.group(1).strip()[:120]
    if candidate.upper() in REF_STOPWORDS:
        return ""
    return candidate


def _same_url_path(url_a: str, url_b: str) -> bool:
    if not url_a or not url_b:
        return False
    pa = urllib.parse.urlsplit(url_a)
    pb = urllib.parse.urlsplit(url_b)
    return (pa.hostname or "").lower() == (pb.hostname or "").lower() and pa.path.rstrip("/") == pb.path.rstrip("/")


def _is_connector_valid_dom_signal(signal: str, *, connector: str) -> bool:
    if not signal.startswith("dom:"):
        return False
    text = signal[4:].strip()
    if not text or LOGIN_TEXT_RE.search(text) or UNRELATED_SUCCESS_RE.search(text):
        return False
    if connector in {"greenhouse", "lever"}:
        # Known ATS confirmation selectors or explicit ATS success wording
        return True
    # For general company portals, require application-related wording in the DOM element
    return bool(APPLICATION_CONTEXT_RE.search(text))


def verify_submission_outcome(
    raw_result: dict[str, Any],
    *,
    connector: str = "",
    allow_already_applied: bool = False,
) -> dict[str, Any]:
    """Classify submission result strictly from captured destination evidence.

    Clicking Submit, HTTP 2xx/3xx, form disappearance, or generic redirects NEVER confirm submission alone.
    """
    conn_key = (connector or str(raw_result.get("connector") or "")).strip().lower()
    submit_clicked = bool(raw_result.get("submit_clicked", False))
    exec_stage = str(raw_result.get("execution_stage") or ("post_submit" if submit_clicked else "pre_submit")).strip().lower()
    initial_url = sanitize_evidence_url(str(raw_result.get("initial_url") or ""), max_len=500)
    final_url = sanitize_evidence_url(str(raw_result.get("final_url") or ""), max_len=500)
    raw_http = raw_result.get("http_status")
    try:
        http_status = int(raw_http) if raw_http is not None else None
    except (TypeError, ValueError):
        http_status = None

    page_title = sanitize_evidence_text(str(raw_result.get("page_title") or ""), max_len=160)
    raw_snippet = str(raw_result.get("page_text_excerpt") or raw_result.get("snippet") or "")
    snippet = sanitize_evidence_text(raw_snippet, max_len=400)
    had_form_after_submit = bool(raw_result.get("had_form_after_submit", False))

    error_category = str(raw_result.get("error_category") or "").strip().lower()
    error_message = sanitize_evidence_text(str(raw_result.get("error_message") or ""), max_len=255)
    security_gate = str(raw_result.get("security_gate") or "").strip().lower()
    missing_fields = [str(f)[:120] for f in (raw_result.get("missing_fields") or []) if str(f).strip()]
    unsupported_controls = [str(c)[:120] for c in (raw_result.get("unsupported_controls") or []) if str(c).strip()]

    explicit_signals = [
        sanitize_evidence_text(str(s), max_len=120)
        for s in (raw_result.get("confirmation_signals") or [])
        if str(s).strip()
    ]
    explicit_errors = [
        sanitize_evidence_text(str(e), max_len=120)
        for e in (raw_result.get("error_signals") or [])
        if str(e).strip()
    ]

    matched_signals: list[str] = list(explicit_signals)
    has_strong_text = False
    for pat in STRONG_CONFIRMATION_PATTERNS:
        m = pat.search(raw_snippet) or pat.search(page_title)
        if m:
            matched_signals.append(f"text:{m.group(0)}")
            has_strong_text = True
    if allow_already_applied:
        for pat in ALREADY_APPLIED_PATTERNS:
            m = pat.search(raw_snippet) or pat.search(page_title)
            if m:
                matched_signals.append(f"text:{m.group(0)}")
                has_strong_text = True

    if final_url and CONFIRMATION_URL_RE.search(final_url) and not LOGIN_URL_RE.search(final_url):
        matched_signals.append(f"url:{final_url}")

    validation_errors: list[str] = list(explicit_errors)
    closed_errors: list[str] = []
    server_errors: list[str] = []
    for pat in VALIDATION_ERROR_PATTERNS:
        m = pat.search(raw_snippet)
        if m:
            validation_errors.append(f"text:{m.group(0)}")
    for pat in CLOSED_LISTING_PATTERNS:
        m = pat.search(raw_snippet)
        if m:
            closed_errors.append(f"closed:{m.group(0)}")
    for pat in AMBIGUOUS_SERVER_ERROR_PATTERNS:
        m = pat.search(raw_snippet)
        if m:
            server_errors.append(f"server:{m.group(0)}")

    detected_errors = list(dict.fromkeys(validation_errors + closed_errors + server_errors))

    conf_ref = sanitize_evidence_text(str(raw_result.get("confirmation_reference") or "").strip(), max_len=120)
    if conf_ref and conf_ref.upper() in REF_STOPWORDS:
        conf_ref = ""
    if not conf_ref:
        conf_ref = sanitize_evidence_text(extract_confirmation_reference(raw_snippet), max_len=120)
    if conf_ref and f"ref:{conf_ref}" not in matched_signals:
        matched_signals.append(f"ref:{conf_ref}")

    matched_signals = list(dict.fromkeys(matched_signals))

    evidence = {
        "connector": conn_key,
        "execution_stage": exec_stage,
        "final_url": final_url,
        "http_status": http_status,
        "page_title": page_title,
        "submit_clicked": submit_clicked,
        "matched_signals": matched_signals,
        "error_signals": detected_errors,
        "confirmation_reference": conf_ref,
        "redacted_snippet": snippet,
        "verified_at": timezone.now().isoformat(),
    }

    def _result(
        status: str,
        *,
        retry_blocked: bool = False,
        reason: str = "",
        details: dict[str, Any] | None = None,
        category: str = "",
        message: str = "",
        ref: str = "",
    ) -> dict[str, Any]:
        return {
            "status": status,
            "retry_blocked": retry_blocked,
            "intervention_reason": reason,
            "intervention_details": details or {},
            "failure_category": category,
            "failure_message": message,
            "confirmation_reference": ref,
            "evidence": evidence,
        }

    def _uncertain(category: str, message: str, detail_msg: str, *, reason: str = "uncertain_outcome", ref: str = "") -> dict[str, Any]:
        return _result(
            ApplicationExecution.STATUS_UNCERTAIN,
            retry_blocked=True,
            reason=reason,
            details={"message": detail_msg},
            category=category,
            message=message,
            ref=ref,
        )

    # 1. Explicit skip
    if error_category == "skipped" or raw_result.get("outcome") == ApplicationExecution.STATUS_SKIPPED:
        return _result(ApplicationExecution.STATUS_SKIPPED, message=error_message or "Application skipped.")

    # 2. Crash/timeout/network failure AFTER submit initiation -> UNCERTAIN (block blind retries!)
    if submit_clicked and error_category in {"timeout", "browser_crash", "network_error", "post_submit_crash"}:
        return _uncertain(
            error_category,
            error_message or "Submission interrupted after submit click; outcome uncertain.",
            "The submission request may have been sent before the browser or network interrupted. "
            "Do not blind-retry; inspect the portal or your confirmation inbox first.",
            ref=conf_ref,
        )

    # 3. Security gates / missing mandatory fields / unsupported controls
    gate_reason = security_gate if security_gate in SECURITY_GATE_REASONS else (
        error_category if error_category in SECURITY_GATE_REASONS else ""
    )
    if gate_reason:
        if submit_clicked:
            return _uncertain(
                gate_reason,
                error_message or f"Post-submit security gate encountered ({gate_reason.replace('_', ' ')}).",
                error_message or f"Security check or login wall ({gate_reason.replace('_', ' ')}) appeared after Submit; inspect portal before retrying.",
                reason=gate_reason,
            )
        return _result(
            ApplicationExecution.STATUS_PENDING_APPROVAL,
            reason=gate_reason,
            details={"message": error_message or f"Manual intervention required ({gate_reason.replace('_', ' ')}). HireFlow never bypasses security controls."},
            category=gate_reason,
            message=error_message or f"Stopped at {gate_reason.replace('_', ' ')}.",
        )

    if missing_fields or error_category == "missing_mandatory_field":
        return _result(
            ApplicationExecution.STATUS_PENDING_APPROVAL,
            reason="missing_mandatory_field",
            details={
                "missing_fields": missing_fields,
                "message": error_message or "Destination form requires mandatory fields not present or approved in your preparation package.",
            },
            category="missing_mandatory_field",
            message=error_message or "Unresolved mandatory form fields detected.",
        )

    if unsupported_controls or error_category == "unsupported_field":
        return _result(
            ApplicationExecution.STATUS_PENDING_APPROVAL,
            reason="unsupported_field",
            details={
                "unsupported_controls": unsupported_controls,
                "message": error_message or "Destination form includes controls requiring manual review or completion.",
            },
            category="unsupported_field",
            message=error_message or "Unsupported form control encountered.",
        )

    # 4. Pre-submit explicit failures (listing closed, unsupported destination, form validation, pre-submit crash)
    if closed_errors or error_category == "job_closed" or (not submit_clicked and http_status in {404, 410}):
        return _result(
            ApplicationExecution.STATUS_FAILED,
            reason="job_closed",
            details={"message": error_message or "Target job listing is closed or unavailable."},
            category="job_closed",
            message=error_message or "Target job listing is closed or no longer accepting applications.",
        )

    if error_category in {
        "unsupported_destination",
        "destination_mismatch",
        "browser_unavailable",
        "browser_crash",
        "timeout",
        "network_error",
        "form_validation_error",
        "form_not_found",
    }:
        return _result(
            ApplicationExecution.STATUS_FAILED,
            reason="destination_mismatch" if error_category == "destination_mismatch" else "",
            details={"message": error_message} if error_message else {},
            category=error_category,
            message=error_message or f"Application failed ({error_category.replace('_', ' ')}).",
        )

    if not submit_clicked and http_status is not None and http_status >= 400:
        cat = "form_validation_error" if http_status in {400, 422} else "pre_submit_server_error" if http_status >= 500 else "pre_submit_http_error"
        return _result(
            ApplicationExecution.STATUS_FAILED,
            category=error_category or cat,
            message=error_message or f"Pre-submission HTTP error ({http_status}) prevented submission.",
        )

    # 5. Post-submit explicit validation rejection vs ambiguous post-submit server error
    if submit_clicked and (validation_errors or http_status in {400, 422}):
        return _result(
            ApplicationExecution.STATUS_FAILED,
            category=error_category or "submission_rejected",
            message=error_message or f"Destination rejected submission ({', '.join(validation_errors[:2]) or f'HTTP {http_status}'}).",
        )

    if submit_clicked and ((http_status is not None and http_status >= 500) or http_status in {408, 429} or server_errors):
        cat = "post_submit_server_error" if (http_status and http_status >= 500) or server_errors else "post_submit_timeout"
        return _uncertain(
            cat,
            error_message or f"Post-submit server error ({http_status or 'server error'}); outcome uncertain.",
            f"Employer server returned an error ({http_status or 'server error'}) after the submission request was sent. "
            "This does not prove the application failed; verify on the portal or confirmation email before retrying.",
        )

    if submit_clicked and http_status is not None and http_status >= 400:
        return _uncertain(
            "post_submit_http_error",
            error_message or f"Unexpected HTTP {http_status} after submission.",
            f"Destination returned HTTP {http_status} after submission attempt. Verify destination status before retrying.",
        )

    # 6. Check disqualifiers before confirmation: login redirect, generic dashboard, unrelated success, another job listing
    combined_text = f"{page_title} {raw_snippet}"
    if submit_clicked and ((final_url and LOGIN_URL_RE.search(final_url)) or LOGIN_TEXT_RE.search(combined_text)):
        return _uncertain(
            "login_redirect_after_submit",
            "Redirected to login page after submission click; outcome uncertain.",
            "Destination redirected to a login/sign-in page after Submit; outcome could not be confirmed.",
            reason="login_required",
        )

    if submit_clicked and not has_strong_text and not conf_ref:
        if (final_url and DASHBOARD_URL_RE.search(final_url)) or DASHBOARD_TEXT_RE.search(combined_text):
            return _uncertain(
                "dashboard_redirect_after_submit",
                "Generic dashboard redirect lacks explicit submission confirmation.",
                "Navigated to a generic dashboard without an explicit application confirmation message.",
            )
        if UNRELATED_SUCCESS_RE.search(combined_text):
            return _uncertain(
                "unrelated_success_page",
                "Generic success notice did not confirm job application submission.",
                "Destination displayed a generic success notice unrelated to job application submission.",
            )
        navigated_elsewhere = bool(initial_url and final_url and not _same_url_path(initial_url, final_url))
        if had_form_after_submit or (navigated_elsewhere and re.search(r"\b(apply\s+for\s+this|submit\s+application|job\s+description)\b", combined_text, re.IGNORECASE)):
            return _uncertain(
                "redirected_to_job_listing",
                "Navigated to another job page without application confirmation.",
                "Navigated to another listing or an active form remained without confirmation evidence.",
            )

    # 7. Confirmed ONLY when destination-specific confirmation evidence exists without errors/disqualifiers.
    #    Generic URL changes or HTTP 2xx/3xx NEVER confirm independently!
    has_valid_dom = any(_is_connector_valid_dom_signal(s, connector=conn_key) for s in matched_signals)
    has_api_signal = any(s.startswith("api:") for s in matched_signals)
    http_ok = http_status in (None, 200, 201, 202, 302, 303)

    if submit_clicked and http_ok and (has_strong_text or has_valid_dom or has_api_signal or bool(conf_ref)):
        return _result(ApplicationExecution.STATUS_CONFIRMED, ref=conf_ref)

    # 8. Submit was triggered without reliable confirmation -> UNCERTAIN (block blind retries!)
    if submit_clicked:
        return _uncertain(
            "no_confirmation_signal",
            "Submit clicked without reliable confirmation evidence; outcome uncertain.",
            "Submit was triggered, but no explicit destination confirmation message, DOM confirmation, "
            "or reference ID was verified. Inspect the portal or your confirmation email before retrying.",
        )

    # 9. Never submitted cleanly and no explicit category -> definitive pre-submit failure
    return _result(
        ApplicationExecution.STATUS_FAILED,
        category=error_category or "execution_incomplete",
        message=error_message or "Application form could not be submitted cleanly before Submit.",
    )
