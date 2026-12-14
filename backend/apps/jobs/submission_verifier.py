import re
from typing import Any

from django.utils import timezone

from .models import ApplicationExecution

STRONG_CONFIRMATION_PATTERNS = (
    re.compile(r"\bthank you for applying\b", re.IGNORECASE),
    re.compile(r"\byour application (?:has been |was )?submitted\b", re.IGNORECASE),
    re.compile(r"\bapplication (?:has been )?submitted\b", re.IGNORECASE),
    re.compile(r"\bwe(?:'ve| have) received your application\b", re.IGNORECASE),
    re.compile(r"\bapplication received\b", re.IGNORECASE),
    re.compile(r"\bsuccessfully applied\b", re.IGNORECASE),
    re.compile(r"\bapplication confirmation\b", re.IGNORECASE),
)

CONFIRMATION_URL_RE = re.compile(
    r"(?:/confirmation|/thank[-_]?you|/thanks|/application[-_]?submitted|[?&]confirmation=)",
    re.IGNORECASE,
)

CONFIRMATION_REF_RE = re.compile(
    r"\b(?:confirmation|reference|application)\s*(?:id|no\.?|number|code|#)\s*[:#-]?\s*([A-Z0-9][A-Z0-9\-]{3,31})\b",
    re.IGNORECASE,
)

ERROR_TEXT_PATTERNS = (
    re.compile(r"\bplease fix (?:the |these )?errors?\b", re.IGNORECASE),
    re.compile(r"\b(?:this|mandatory|required) field(?:s)? (?:is|are) required\b", re.IGNORECASE),
    re.compile(r"\bunable to submit\b", re.IGNORECASE),
    re.compile(r"\bsomething went wrong\b", re.IGNORECASE),
    re.compile(r"\bsubmission failed\b", re.IGNORECASE),
    re.compile(r"\bposition (?:has been |is )?closed\b", re.IGNORECASE),
    re.compile(r"\bno longer accepting applications\b", re.IGNORECASE),
)

SECURITY_GATE_REASONS = {
    "captcha_required",
    "mfa_required",
    "anti_bot_blocked",
    "login_required",
    "session_expired",
}

EMAIL_MASK_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
PHONE_MASK_RE = re.compile(r"(?:\+?\d[\d\s\-().]{7,}\d)")
TOKEN_MASK_RE = re.compile(r"\b(?:Bearer\s+\S+|(?:sessionid|csrftoken|li_at|naukri\w*)=[^\s;]+)", re.IGNORECASE)


def sanitize_evidence_text(raw_text: str, *, max_len: int = 400) -> str:
    cleaned = " ".join((raw_text or "").split())
    cleaned = EMAIL_MASK_RE.sub("[redacted-email]", cleaned)
    cleaned = TOKEN_MASK_RE.sub("[redacted-token]", cleaned)
    cleaned = PHONE_MASK_RE.sub("[redacted-phone]", cleaned)
    return cleaned[:max_len]


def extract_confirmation_reference(text: str) -> str:
    match = CONFIRMATION_REF_RE.search(text or "")
    return match.group(1).strip()[:120] if match else ""


def verify_submission_outcome(raw_result: dict[str, Any]) -> dict[str, Any]:
    """Classify submission result strictly from captured destination evidence.

    Clicking a Submit button or seeing navigation/form disappearance alone NEVER verifies submission.
    """
    submit_clicked = bool(raw_result.get("submit_clicked", False))
    final_url = str(raw_result.get("final_url") or "")[:500]
    http_status = raw_result.get("http_status")
    page_title = sanitize_evidence_text(str(raw_result.get("page_title") or ""), max_len=160)
    raw_snippet = str(raw_result.get("page_text_excerpt") or raw_result.get("snippet") or "")
    snippet = sanitize_evidence_text(raw_snippet, max_len=400)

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
    for pat in STRONG_CONFIRMATION_PATTERNS:
        m = pat.search(raw_snippet) or pat.search(page_title)
        if m:
            matched_signals.append(f"text:{m.group(0)}")
    if final_url and CONFIRMATION_URL_RE.search(final_url):
        matched_signals.append(f"url:{final_url}")

    detected_errors: list[str] = list(explicit_errors)
    for pat in ERROR_TEXT_PATTERNS:
        m = pat.search(raw_snippet)
        if m:
            detected_errors.append(f"text:{m.group(0)}")

    conf_ref = str(raw_result.get("confirmation_reference") or "").strip()[:120]
    if not conf_ref:
        conf_ref = extract_confirmation_reference(raw_snippet)
    if conf_ref and f"ref:{conf_ref}" not in matched_signals:
        matched_signals.append(f"ref:{conf_ref}")

    # Deduplicate while preserving order
    matched_signals = list(dict.fromkeys(matched_signals))
    detected_errors = list(dict.fromkeys(detected_errors))

    evidence = {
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

    # 1. Explicit skip
    if error_category == "skipped" or raw_result.get("outcome") == ApplicationExecution.STATUS_SKIPPED:
        return {
            "status": ApplicationExecution.STATUS_SKIPPED,
            "retry_blocked": False,
            "intervention_reason": "",
            "intervention_details": {},
            "failure_category": "",
            "failure_message": error_message or "Application skipped.",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    # 2. If submit was ALREADY clicked and transport/browser crashed or timed out -> UNCERTAIN!
    if submit_clicked and error_category in {"timeout", "browser_crash", "network_error", "post_submit_crash"}:
        return {
            "status": ApplicationExecution.STATUS_UNCERTAIN,
            "retry_blocked": True,
            "intervention_reason": "uncertain_outcome",
            "intervention_details": {
                "message": (
                    "The submission request may have been sent before the connection or browser interrupted. "
                    "Do not blind-retry; inspect the portal or your confirmation inbox first."
                ),
            },
            "failure_category": error_category,
            "failure_message": error_message or "Submission interrupted after submit click; outcome uncertain.",
            "confirmation_reference": conf_ref,
            "evidence": evidence,
        }

    # 3. Security gates / missing mandatory fields / unsupported controls BEFORE confirmed submission -> pending intervention
    gate_reason = security_gate if security_gate in SECURITY_GATE_REASONS else (
        error_category if error_category in SECURITY_GATE_REASONS else ""
    )
    if gate_reason:
        return {
            "status": ApplicationExecution.STATUS_PENDING_APPROVAL,
            "retry_blocked": False,
            "intervention_reason": gate_reason,
            "intervention_details": {
                "message": error_message
                or f"Manual intervention required ({gate_reason.replace('_', ' ')}). HireFlow never bypasses security controls.",
            },
            "failure_category": gate_reason,
            "failure_message": error_message or f"Stopped at {gate_reason.replace('_', ' ')}.",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    if missing_fields or error_category == "missing_mandatory_field":
        return {
            "status": ApplicationExecution.STATUS_PENDING_APPROVAL,
            "retry_blocked": False,
            "intervention_reason": "missing_mandatory_field",
            "intervention_details": {
                "missing_fields": missing_fields,
                "message": error_message
                or "Destination form requires mandatory fields not present or approved in your preparation package.",
            },
            "failure_category": "missing_mandatory_field",
            "failure_message": error_message or "Unresolved mandatory form fields detected.",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    if unsupported_controls or error_category == "unsupported_field":
        return {
            "status": ApplicationExecution.STATUS_PENDING_APPROVAL,
            "retry_blocked": False,
            "intervention_reason": "unsupported_field",
            "intervention_details": {
                "unsupported_controls": unsupported_controls,
                "message": error_message
                or "Destination form includes controls requiring manual review or completion.",
            },
            "failure_category": "unsupported_field",
            "failure_message": error_message or "Unsupported form control encountered.",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    # 4. Pre-submit or explicit failures (job closed, unsupported destination, form validation, pre-submit crash)
    if error_category in {
        "unsupported_destination",
        "destination_mismatch",
        "job_closed",
        "browser_unavailable",
        "browser_crash",
        "timeout",
        "network_error",
        "form_validation_error",
        "form_not_found",
    }:
        return {
            "status": ApplicationExecution.STATUS_FAILED,
            "retry_blocked": False,
            "intervention_reason": error_category if error_category in {"job_closed", "destination_mismatch"} else "",
            "intervention_details": {"message": error_message} if error_message else {},
            "failure_category": error_category,
            "failure_message": error_message or f"Application failed ({error_category.replace('_', ' ')}).",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    # 5. Post-submit verification: error signals take precedence over confirmation heuristics
    if detected_errors or (http_status is not None and int(http_status) >= 400):
        return {
            "status": ApplicationExecution.STATUS_FAILED,
            "retry_blocked": False,
            "intervention_reason": "",
            "intervention_details": {},
            "failure_category": error_category or "submission_rejected",
            "failure_message": error_message or f"Destination returned validation/submission error ({', '.join(detected_errors[:2]) or http_status}).",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    # 6. Confirmed ONLY when reliable confirmation signals exist without error!
    has_text_or_dom_confirmation = any(
        sig.startswith(("text:", "dom:", "api:")) for sig in matched_signals
    )
    has_url_confirmation = any(sig.startswith("url:") for sig in matched_signals)
    has_ref_confirmation = bool(conf_ref)

    if submit_clicked and (has_text_or_dom_confirmation or has_ref_confirmation or (has_url_confirmation and (http_status in (None, 200, 201, 202, 302, 303)))):
        return {
            "status": ApplicationExecution.STATUS_CONFIRMED,
            "retry_blocked": False,
            "intervention_reason": "",
            "intervention_details": {},
            "failure_category": "",
            "failure_message": "",
            "confirmation_reference": conf_ref,
            "evidence": evidence,
        }

    # 7. Form was submitted/clicked without reliable confirmation -> UNCERTAIN (block blind retries!)
    if submit_clicked:
        return {
            "status": ApplicationExecution.STATUS_UNCERTAIN,
            "retry_blocked": True,
            "intervention_reason": "uncertain_outcome",
            "intervention_details": {
                "message": (
                    "Submit was triggered, but no explicit confirmation message or reference ID was detected. "
                    "Verify on the employer portal or inbox before retrying."
                ),
            },
            "failure_category": "no_confirmation_signal",
            "failure_message": "Submit clicked without reliable confirmation evidence; outcome uncertain.",
            "confirmation_reference": "",
            "evidence": evidence,
        }

    # Never submitted cleanly and no known category -> safe failure
    return {
        "status": ApplicationExecution.STATUS_FAILED,
        "retry_blocked": False,
        "intervention_reason": "",
        "intervention_details": {},
        "failure_category": error_category or "execution_incomplete",
        "failure_message": error_message or "Application form could not be submitted cleanly.",
        "confirmation_reference": "",
        "evidence": evidence,
    }
