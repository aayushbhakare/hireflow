"""Playwright page handlers for form inspection, safe filling, security-gate detection, and submission verification."""

import json
import os
import re
from typing import Any
import urllib.parse

MAX_FORM_STEPS = 5


def _allowed_target_domains(payload: dict[str, Any]) -> list[str]:
    allowed = [
        str(d).strip().lstrip(".").lower()
        for d in (payload.get("allowed_target_domains") or [])
        if str(d).strip()
    ]
    target_url = str(payload.get("target_url") or "").strip()
    if target_url:
        host = (urllib.parse.urlsplit(target_url).hostname or "").strip().lower()
        if host and host not in allowed:
            allowed.append(host)
    connector = str(payload.get("connector") or "").strip().lower()
    if connector == "greenhouse" and "greenhouse.io" not in allowed:
        allowed.append("greenhouse.io")
    elif connector == "lever" and "lever.co" not in allowed:
        allowed.append("lever.co")
    return allowed


def _is_allowed_page_url(page_url: str, payload: dict[str, Any]) -> bool:
    url_str = str(page_url or "").strip()
    if not url_str or url_str == "about:blank":
        return True
    parsed = urllib.parse.urlsplit(url_str)
    if parsed.scheme.lower() != "https":
        return False
    host = (parsed.hostname or "").strip().lstrip(".").lower()
    if not host:
        return False
    allowed = _allowed_target_domains(payload)
    if not allowed:
        return True
    return any(host == dom or host.endswith(f".{dom}") for dom in allowed)


def record_stage(payload: dict[str, Any], stage: str, *, submit_clicked: bool = False, final_url: str = "") -> None:
    """Persist lightweight execution stage marker inside the worker's temp directory for crash recovery."""
    stage_file = str(payload.get("stage_file") or "").strip()
    if not stage_file:
        return
    try:
        with open(stage_file, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "stage": stage,
                    "submit_clicked": bool(submit_clicked),
                    "final_url": str(final_url or "")[:500],
                },
                fh,
            )
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        pass

CAPTCHA_SELECTORS = (
    "iframe[src*='recaptcha']",
    "iframe[src*='hcaptcha']",
    "iframe[src*='challenges.cloudflare.com']",
    ".g-recaptcha",
    ".h-captcha",
    ".cf-turnstile",
    "[data-sitekey]",
)

CAPTCHA_TEXT_RE = re.compile(
    r"\b(verify you are human|complete the captcha|captcha verification|security check|i am not a robot)\b",
    re.IGNORECASE,
)

MFA_TEXT_RE = re.compile(
    r"\b(two-factor authentication|enter verification code|one-time password|enter otp|authenticator app|mfa code)\b",
    re.IGNORECASE,
)

ANTI_BOT_TEXT_RE = re.compile(
    r"\b(access denied|checking your browser|just a moment|attention required|bot detection|unusual traffic)\b",
    re.IGNORECASE,
)

CONFIRMATION_SELECTORS = (
    "#application_confirmation",
    "[data-qa='msg-submit-success']",
    ".application-confirmation",
    ".confirmation-message",
)

ERROR_SELECTORS = (
    ".field_with_errors",
    ".error-message",
    "[role='alert']",
    ".form-error",
    ".validation-error",
)

SENSITIVE_CONTROL_RE = re.compile(
    r"\b(sponsor(?:ship)?|visa|work authorization|authorized to work|right to work|citizenship|"
    r"background check|criminal|drug screen|veteran|disability|gender|race|ethnicity|eeo|attest|certify)\b",
    re.IGNORECASE,
)

FIELD_MATCH_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("first name", "first_name", "given name"), "first_name"),
    (("last name", "last_name", "family name", "surname"), "last_name"),
    (("full name", "full_name", "your name", "candidate name", "name"), "full_name"),
    (("email", "e-mail", "email address"), "email"),
    (("phone", "mobile", "telephone", "phone number"), "phone"),
    (("location", "city", "address", "current location"), "location"),
    (("linkedin",), "linkedin_url"),
    (("github",), "github_url"),
    (("portfolio", "website", "personal site"), "portfolio_url"),
    (("employment history", "employer", "company"), "employment_history"),
    (("headline", "current role", "current title"), "headline"),
    (("notice period", "notice", "availability"), "notice_period"),
    (("expected salary", "salary", "compensation"), "expected_salary"),
    (("years of experience", "experience_years", "total experience"), "work_experience_years"),
    (("education", "degree", "university"), "education_highest"),
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def detect_security_gates(page) -> str:
    """Return security gate reason code if CAPTCHA, MFA, login wall, or anti-bot challenge is present."""
    for sel in CAPTCHA_SELECTORS:
        try:
            if page.locator(sel).count() > 0:
                return "captcha_required"
        except Exception:
            continue

    try:
        has_password = page.locator("input[type='password']").count() > 0
    except Exception:
        has_password = False

    try:
        body_text = (page.inner_text("body") or "")[:6000]
    except Exception:
        body_text = ""

    if CAPTCHA_TEXT_RE.search(body_text):
        return "captcha_required"
    if MFA_TEXT_RE.search(body_text):
        return "mfa_required"
    if ANTI_BOT_TEXT_RE.search(body_text):
        return "anti_bot_blocked"
    if has_password:
        return "login_required"
    return ""


def _collect_confirmation_and_errors(page) -> tuple[list[str], list[str], str]:
    conf_signals: list[str] = []
    err_signals: list[str] = []

    for sel in CONFIRMATION_SELECTORS:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                txt = (loc.first.inner_text() or "").strip()
                if txt:
                    conf_signals.append(f"dom:{txt[:100]}")
        except Exception:
            continue

    for sel in ERROR_SELECTORS:
        try:
            loc = page.locator(sel)
            if loc.count() > 0:
                txt = (loc.first.inner_text() or "").strip()
                if txt:
                    err_signals.append(f"dom:{txt[:100]}")
        except Exception:
            continue

    try:
        excerpt = (page.inner_text("body") or "")[:1500]
    except Exception:
        excerpt = ""

    return conf_signals, err_signals, excerpt


def _extract_controls_metadata(page) -> list[dict[str, Any]]:
    """Inspect visible interactive form controls using a static read-only DOM query."""
    return page.evaluate(
        """() => {
            const form = document.querySelector('#application_form, form[action*="apply"], form') || document.body;
            if (!form) return [];
            const elements = Array.from(form.querySelectorAll('input, textarea, select'));
            const results = [];
            const seenNames = new Set();

            function labelFor(el) {
                if (el.getAttribute('aria-label')) return el.getAttribute('aria-label').trim();
                if (el.id) {
                    const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                    if (lbl && lbl.innerText) return lbl.innerText.trim();
                }
                const parentLabel = el.closest('label');
                if (parentLabel && parentLabel.innerText) return parentLabel.innerText.trim();
                const fieldWrap = el.closest('.field, .form-group, .application-question, li, tr');
                if (fieldWrap) {
                    const lbl = fieldWrap.querySelector('label, .label, th');
                    if (lbl && lbl.innerText) return lbl.innerText.trim();
                }
                return (el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '').trim();
            }

            function isShown(el) {
                let cur = el;
                while (cur && cur.nodeType === 1) {
                    const cs = window.getComputedStyle(cur);
                    if (cs.display === 'none' || cs.visibility === 'hidden') return false;
                    cur = cur.parentElement;
                }
                return true;
            }

            elements.forEach((el, idx) => {
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || (tag === 'select' ? 'select' : tag)).toLowerCase();
                if (['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) return;
                if (el.disabled || !isShown(el)) return;
                const name = el.getAttribute('name') || el.id || `ctrl_${idx}`;
                const key = type === 'radio' ? `radio:${name}` : `idx:${idx}:${name}`;
                if (type === 'radio' && seenNames.has(key)) return;
                seenNames.add(key);

                const lbl = labelFor(el);
                const required = Boolean(
                    el.required ||
                    el.getAttribute('aria-required') === 'true' ||
                    lbl.includes('*')
                );
                let options = [];
                if (tag === 'select') {
                    options = Array.from(el.options || [])
                        .filter(o => !o.disabled)
                        .map(o => ({ value: o.value, label: (o.textContent || '').trim() }));
                } else if (type === 'radio') {
                    const radios = form.querySelectorAll(`input[type="radio"][name="${CSS.escape(el.name)}"]`);
                    options = Array.from(radios).map((r, rIdx) => ({
                        value: r.value,
                        label: labelFor(r) || r.value || `Option ${rIdx + 1}`,
                    }));
                }
                results.push({
                    index: idx,
                    tag,
                    type,
                    id: el.id || '',
                    name,
                    label: lbl,
                    required,
                    accept: (el.getAttribute('accept') || '').toLowerCase(),
                    options,
                });
            });
            return results;
        }"""
    )


def _match_prepared_value(
    ctrl: dict[str, Any],
    *,
    fields: dict[str, dict[str, Any]],
    answers: list[dict[str, Any]],
    custom_label_map: dict[str, str],
) -> tuple[str, bool]:
    """Return (value, is_matched) from approved fields/answers ONLY. Never guesses sensitive declarations."""
    raw_label = str(ctrl.get("label") or "")
    raw_name = str(ctrl.get("name") or "")
    combined = f"{raw_label} {raw_name}".strip()
    norm = _norm(combined)

    # Sensitive controls strictly require matching an explicitly approved sensitive field/answer.
    if SENSITIVE_CONTROL_RE.search(combined):
        for s_key in ("visa_sponsorship", "work_authorization", "background_check_consent", "legal_attestation"):
            spec = fields.get(s_key)
            if not spec or not spec.get("is_approved") or not spec.get("value"):
                continue
            if (
                (s_key == "visa_sponsorship" and ("sponsor" in norm or "visa" in norm))
                or (s_key == "work_authorization" and ("authoriz" in norm or "right to work" in norm or "citizenship" in norm))
                or (s_key == "background_check_consent" and ("background" in norm or "criminal" in norm or "drug" in norm))
                or (
                    s_key == "legal_attestation"
                    and ("attest" in norm or "certify" in norm or "legal" in norm)
                    and not any(tok in norm for tok in ("authoriz", "visa", "sponsor", "background", "criminal"))
                )
            ):
                return str(spec["value"]), True

        for ans in answers:
            if ans.get("is_sensitive") and ans.get("is_approved") and ans.get("answer"):
                q_norm = _norm(str(ans.get("question_text") or ""))
                if q_norm and (q_norm == norm or (len(norm) >= 6 and norm in q_norm) or (len(q_norm) >= 6 and q_norm in norm)):
                    return str(ans["answer"]), True
        return "", False

    # Check custom/AI label mappings first
    if raw_label in custom_label_map:
        mapped_key = custom_label_map[raw_label]
        if mapped_key in fields and fields[mapped_key].get("value"):
            return str(fields[mapped_key]["value"]), True

    # Standard verified non-sensitive field alias match
    for phrases, field_key in FIELD_MATCH_RULES:
        spec = fields.get(field_key)
        if spec and spec.get("value"):
            for phrase in phrases:
                p_norm = _norm(phrase)
                if p_norm and (norm == p_norm or p_norm in norm):
                    return str(spec["value"]), True

    # Approved screening answer match by normalized question overlap
    ctrl_words = {w for w in norm.split() if len(w) >= 3}
    for ans in answers:
        if ans.get("is_sensitive") or not ans.get("is_approved") or not ans.get("answer"):
            continue
        q_norm = _norm(str(ans.get("question_text") or ""))
        if not q_norm:
            continue
        if q_norm == norm or (len(norm) >= 6 and norm in q_norm) or (len(q_norm) >= 6 and q_norm in norm):
            return str(ans["answer"]), True
        q_words = {w for w in q_norm.split() if len(w) >= 3}
        if ctrl_words and q_words and len(ctrl_words & q_words) >= max(2, min(len(q_words), 3)):
            return str(ans["answer"]), True

    return "", False


def _attr_sel(attr: str, val: str) -> str:
    escaped = str(val or "").replace("\\", "\\\\").replace('"', '\\"')
    return f'[{attr}="{escaped}"]'


def _fill_control(page, ctrl: dict[str, Any], value: str, resume_path: str) -> str:
    """Fill a control safely; returns empty string on success or unsupported reason."""
    form_loc = page.locator("#application_form, form[action*='apply'], form").first
    if form_loc.count() == 0:
        form_loc = page.locator("body")
    ctrl_id = ctrl.get("id") or ""
    ctrl_name = ctrl.get("name") or ""
    tag = ctrl["tag"]
    ctype = ctrl["type"]

    if ctype == "file":
        if not resume_path:
            return "missing_resume_file"
        label_norm = _norm(f"{ctrl.get('label', '')} {ctrl_name}")
        if any(tok in label_norm for tok in ("cover letter", "cover_letter")):
            return ""  # Do not upload resume into optional cover-letter upload slots.
        locator = (
            form_loc.locator(f"input[type='file']{_attr_sel('id', ctrl_id)}").first
            if ctrl_id
            else form_loc.locator(f"input[type='file']{_attr_sel('name', ctrl_name)}").first
        )
        if locator.count() == 0:
            locator = form_loc.locator("input[type='file']").first
        locator.set_input_files(resume_path)
        return ""

    if ctype in {"date", "color", "range"}:
        return f"unsupported_type:{ctype}"

    if ctrl_id:
        locator = form_loc.locator(_attr_sel("id", ctrl_id)).first
    elif ctrl_name:
        locator = form_loc.locator(_attr_sel("name", ctrl_name)).first
    else:
        return "unaddressable_control"

    if ctype in {"text", "email", "tel", "url", "number", "textarea", "search"} or tag == "textarea":
        locator.fill(value)
        return ""

    if tag == "select":
        opts = ctrl.get("options") or []
        val_low = value.strip().lower()
        for opt in opts:
            if str(opt.get("value", "")).lower() == val_low or str(opt.get("label", "")).lower() == val_low:
                locator.select_option(value=opt["value"])
                return ""
        for opt in opts:
            if val_low and val_low in str(opt.get("label", "")).lower():
                locator.select_option(value=opt["value"])
                return ""
        return "no_matching_select_option"

    if ctype == "checkbox":
        val_low = value.strip().lower()
        affirm = {"yes", "true", "1", "agree", "consent", "consented", "attested", "checked", "authorized"}
        decline = {"no", "false", "0", "decline", "declined", "disagree"}
        if val_low in affirm or val_low.startswith(("yes", "agree", "consent", "attest", "authorized")):
            locator.check()
            return ""
        if ctrl.get("required") and (val_low in decline or val_low.startswith(("no ", "do not"))):
            return "required_checkbox_declined"
        return ""

    if ctype == "radio":
        val_low = value.strip().lower()
        radios = form_loc.locator(f"input[type='radio']{_attr_sel('name', ctrl_name)}")
        for idx, opt in enumerate(ctrl.get("options") or []):
            opt_lbl = str(opt.get("label", "")).lower()
            opt_val = str(opt.get("value", "")).lower()
            if val_low == opt_val or val_low in opt_lbl:
                radios.nth(idx).check()
                return ""
        return "no_matching_radio_option"

    return f"unsupported_control:{ctype}"


def _find_action_button(page, *, step_buttons: tuple[str, ...], allow_submit_fallback: bool = False) -> Any:
    def _first_visible(loc) -> Any:
        try:
            total = min(loc.count(), 8)
        except Exception:
            return None
        for idx in range(total):
            cand = loc.nth(idx)
            try:
                if cand.is_visible() and not cand.is_disabled():
                    return cand
            except Exception:
                continue
        return None

    for pattern in step_buttons:
        loc = page.locator("button, input[type='submit'], input[type='button']").filter(
            has_text=re.compile(pattern, re.IGNORECASE)
        )
        found = _first_visible(loc)
        if found is not None:
            return found

    if allow_submit_fallback:
        return _first_visible(page.locator("button[type='submit'], input[type='submit']"))
    return None


def execute_connector_flow(
    page,
    payload: dict[str, Any],
    *,
    response_status: int | None = None,
    stage_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run inspection or end-to-end form execution on an already navigated Playwright Page."""
    mode = payload.get("mode", "submit")
    connector_key = str(payload.get("connector") or "")
    fields = payload.get("fields") or {}
    answers = payload.get("answers") or []
    custom_label_map = payload.get("custom_label_map") or {}
    resume_path = str(payload.get("resume_file_path") or "")
    initial_url = page.url

    gate = detect_security_gates(page)
    if gate:
        record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
        _, _, excerpt = _collect_confirmation_and_errors(page)
        return {
            "connector": connector_key,
            "execution_stage": "pre_submit",
            "submit_clicked": False,
            "security_gate": gate,
            "initial_url": initial_url,
            "final_url": page.url,
            "http_status": response_status,
            "page_title": page.title(),
            "page_text_excerpt": excerpt,
        }

    # Read-only check when resolving an uncertain outcome
    if mode == "inspect_uncertain":
        conf_signals, err_signals, excerpt = _collect_confirmation_and_errors(page)
        return {
            "connector": connector_key,
            "execution_stage": "inspect_uncertain",
            "submit_clicked": False,
            "initial_url": initial_url,
            "final_url": page.url,
            "http_status": response_status,
            "page_title": page.title(),
            "page_text_excerpt": excerpt,
            "confirmation_signals": conf_signals,
            "error_signals": err_signals,
        }

    for _step in range(MAX_FORM_STEPS):
        if not _is_allowed_page_url(page.url, payload):
            record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
            return {
                "connector": connector_key,
                "execution_stage": "pre_submit",
                "submit_clicked": False,
                "error_category": "destination_mismatch",
                "error_message": "Browser page moved to an unverified destination domain prior to submission.",
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": response_status,
            }
        record_stage(payload, "filling_form", submit_clicked=False, final_url=page.url)
        gate = detect_security_gates(page)
        if gate:
            record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
            _, _, excerpt = _collect_confirmation_and_errors(page)
            return {
                "connector": connector_key,
                "execution_stage": "pre_submit",
                "submit_clicked": False,
                "security_gate": gate,
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": response_status,
                "page_title": page.title(),
                "page_text_excerpt": excerpt,
            }

        controls = _extract_controls_metadata(page)
        if not controls and _step == 0:
            record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
            _, _, excerpt = _collect_confirmation_and_errors(page)
            return {
                "connector": connector_key,
                "execution_stage": "pre_submit",
                "submit_clicked": False,
                "error_category": "form_not_found",
                "error_message": "No interactive application form controls were found at the destination URL.",
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": response_status,
                "page_title": page.title(),
                "page_text_excerpt": excerpt,
            }

        missing_fields: list[str] = []
        unsupported_controls: list[str] = []

        for ctrl in controls:
            label = str(ctrl.get("label") or ctrl.get("name") or "Unnamed field")
            if ctrl["type"] == "file":
                lbl_low = label.lower()
                if any(tok in lbl_low for tok in ("cover letter", "cover_letter")):
                    continue
                if mode == "inspect_form":
                    continue
                err = _fill_control(page, ctrl, "", resume_path)
                if err and ctrl.get("required"):
                    missing_fields.append(label)
                continue

            val, matched = _match_prepared_value(
                ctrl,
                fields=fields,
                answers=answers,
                custom_label_map=custom_label_map,
            )
            if not matched:
                if ctrl.get("required"):
                    missing_fields.append(label)
                continue

            if mode == "inspect_form":
                continue

            fill_err = _fill_control(page, ctrl, val, resume_path)
            if fill_err:
                if ctrl.get("required") or fill_err.startswith("unsupported"):
                    unsupported_controls.append(f"{label} ({fill_err})")

        if missing_fields or unsupported_controls:
            record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
            _, _, excerpt = _collect_confirmation_and_errors(page)
            return {
                "connector": connector_key,
                "execution_stage": "pre_submit",
                "submit_clicked": False,
                "error_category": "missing_mandatory_field" if missing_fields else "unsupported_field",
                "missing_fields": missing_fields,
                "unsupported_controls": unsupported_controls,
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": response_status,
                "page_title": page.title(),
                "page_text_excerpt": excerpt,
            }

        if mode == "inspect_form":
            _, _, excerpt = _collect_confirmation_and_errors(page)
            return {
                "connector": connector_key,
                "execution_stage": "pre_submit",
                "submit_clicked": False,
                "inspected_controls": len(controls),
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": response_status,
                "page_title": page.title(),
                "page_text_excerpt": excerpt,
            }

        # Check for Next / Continue multi-step transition BEFORE final Submit
        next_btn = _find_action_button(page, step_buttons=(r"^\s*(?:next|continue|review)\s*$",))
        submit_btn = _find_action_button(
            page,
            step_buttons=(r"submit\s+application", r"submit", r"apply\s+now", r"^apply$"),
            allow_submit_fallback=True,
        )

        if next_btn is not None and (submit_btn is None or _step < MAX_FORM_STEPS - 1):
            next_btn.click()
            try:
                page.wait_for_load_state("domcontentloaded", timeout=5000)
            except Exception:
                pass
            continue

        if submit_btn is None:
            record_stage(payload, "pre_submit_stopped", submit_clicked=False, final_url=page.url)
            _, _, excerpt = _collect_confirmation_and_errors(page)
            return {
                "connector": connector_key,
                "execution_stage": "pre_submit",
                "submit_clicked": False,
                "error_category": "form_not_found",
                "error_message": "Application Submit button was not found on the form.",
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": response_status,
                "page_title": page.title(),
                "page_text_excerpt": excerpt,
            }

        if stage_state is not None:
            stage_state["clicked"] = True
        record_stage(payload, "submit_initiated", submit_clicked=True, final_url=page.url)

        sub_responses: list[dict[str, Any]] = []

        def _on_submit_response(resp):
            try:
                req = resp.request
                if req.is_navigation_request() or req.method in {"POST", "PUT", "PATCH"}:
                    sub_responses.append(
                        {
                            "status": resp.status,
                            "is_nav": bool(req.is_navigation_request()),
                            "url": resp.url,
                        }
                    )
            except Exception:
                pass

        attached = False
        try:
            page.on("response", _on_submit_response)
            attached = True
        except Exception:
            pass

        submit_clicked = True
        try:
            submit_btn.click()
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=4000)
                except Exception:
                    pass
        except Exception as exc:
            return {
                "connector": connector_key,
                "execution_stage": "post_submit",
                "submit_clicked": submit_clicked,
                "error_category": "post_submit_crash",
                "error_message": f"Browser error after clicking Submit: {str(exc)[:180]}",
                "initial_url": initial_url,
                "final_url": page.url,
                "http_status": sub_responses[-1]["status"] if sub_responses else response_status,
            }
        finally:
            if attached:
                try:
                    page.remove_listener("response", _on_submit_response)
                except Exception:
                    pass

        post_http_status = response_status
        if sub_responses:
            error_resps = [r for r in sub_responses if int(r["status"]) >= 400]
            if error_resps:
                post_http_status = error_resps[-1]["status"]
            else:
                nav_resps = [r for r in sub_responses if r.get("is_nav")]
                post_http_status = nav_resps[-1]["status"] if nav_resps else sub_responses[-1]["status"]

        record_stage(payload, "post_submit_completed", submit_clicked=True, final_url=page.url)
        gate_after = detect_security_gates(page)
        conf_signals, err_signals, excerpt = _collect_confirmation_and_errors(page)
        remaining_submit_btn = _find_action_button(
            page,
            step_buttons=(r"submit\s+application", r"submit", r"apply\s+now", r"^apply$"),
            allow_submit_fallback=True,
        )
        return {
            "connector": connector_key,
            "execution_stage": "post_submit",
            "submit_clicked": True,
            "security_gate": gate_after,
            "initial_url": initial_url,
            "final_url": page.url,
            "http_status": post_http_status,
            "initial_http_status": response_status,
            "page_title": page.title(),
            "page_text_excerpt": excerpt,
            "confirmation_signals": conf_signals,
            "error_signals": err_signals,
            "had_form_after_submit": remaining_submit_btn is not None and not conf_signals,
        }

    _, _, excerpt = _collect_confirmation_and_errors(page)
    return {
        "connector": connector_key,
        "execution_stage": "pre_submit",
        "submit_clicked": False,
        "error_category": "unsupported_field",
        "error_message": "Multi-step form exceeded maximum supported steps.",
        "initial_url": initial_url,
        "final_url": page.url,
        "http_status": response_status,
        "page_title": page.title(),
        "page_text_excerpt": excerpt,
    }
