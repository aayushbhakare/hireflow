import re
from typing import Any

from apps.candidates.models import CandidateProfile, Education
from apps.preferences.models import JobPreference
from apps.resumes.models import Resume
from apps.resumes.profile_sync import detect_profile_conflicts

from .evaluation_evidence import CandidateEvidenceSnapshot
from .models import ApplicationFieldMapping, ApplicationPreparation, CanonicalJob

SENSITIVE_FIELD_SPECS: list[dict[str, str]] = [
    {
        "field_key": "work_authorization",
        "field_label": "Work Authorization Status",
        "pattern": r"\b(work authorization|authorized to work|right to work|citizenship|employment eligibility|work permit|security clearance)\b",
        "notes_required": "Requested by this job — enter your exact authorization status and approve explicitly.",
        "notes_optional": "Optional sensitive placeholder (not requested in job text); leave blank unless needed.",
    },
    {
        "field_key": "visa_sponsorship",
        "field_label": "Visa Sponsorship Requirement",
        "pattern": r"\b(visa sponsorship|sponsor(?:ing)?\s+(?:a\s+)?visa|sponsorship|h-?1b|work visa)\b",
        "notes_required": "Requested by this job — specify whether sponsorship is required and approve explicitly.",
        "notes_optional": "Optional sensitive placeholder (not requested in job text); leave blank unless needed.",
    },
    {
        "field_key": "background_check_consent",
        "field_label": "Background Check Consent",
        "pattern": r"\b(background check|background screening|criminal(?: history| background)? check|drug screen(?:ing)?)\b",
        "notes_required": "Requested by this job — requires your explicit consent decision; HireFlow never auto-consents.",
        "notes_optional": "Optional sensitive placeholder (not requested in job text); leave blank unless needed.",
    },
    {
        "field_key": "legal_attestation",
        "field_label": "Application Accuracy & Legal Attestations",
        "pattern": r"\b(legal attestation|attest(?:ation)?|certify that all|truthfulness declaration|under penalty of perjury|equal employment opportunity|eeo consent)\b",
        "notes_required": "Requested by this job — confirm you are ready to attest accuracy on the external form.",
        "notes_optional": "Optional sensitive placeholder (not requested in job text); leave blank unless needed.",
    },
]


def _detect_requested_sensitive_fields(job: CanonicalJob) -> set[str]:
    chunks = [job.description or ""]
    analysis = getattr(job, "analysis", None)
    if analysis and isinstance(analysis.structured_data, dict):
        other_req = analysis.structured_data.get("other_requirements") or {}
        for key in ("additional_conditions", "required_qualifications", "preferred_qualifications"):
            for item in other_req.get(key) or []:
                if isinstance(item, dict) and item.get("text"):
                    chunks.append(str(item["text"]))
    corpus = "\n".join(chunks)
    requested: set[str] = set()
    for spec in SENSITIVE_FIELD_SPECS:
        if re.search(spec["pattern"], corpus, re.IGNORECASE):
            requested.add(spec["field_key"])
    return requested


def _confirmed_personal_value(selected_resume: Resume | None, key: str) -> str:
    if selected_resume is None:
        return ""
    ext = getattr(selected_resume, "extraction", None)
    if ext is None or not ext.is_user_reviewed:
        return ""
    confirmed = set(ext.confirmed_sections or [])
    if "personal" not in confirmed and key not in confirmed:
        return ""
    personal = (ext.reviewed_data or {}).get("personal") or {}
    return str(personal.get(key) or "").strip()


def _unconfirmed_personal_hint(selected_resume: Resume | None, key: str) -> bool:
    if selected_resume is None:
        return False
    ext = getattr(selected_resume, "extraction", None)
    if ext is None or ext.is_user_reviewed:
        return False
    personal = (ext.reviewed_data or {}).get("personal") or {}
    return bool(str(personal.get(key) or "").strip())


def _highest_education_info(profile: CandidateProfile | None) -> tuple[str, str]:
    if profile is None:
        return "", ""
    edus = list(
        Education.objects.filter(profile=profile, is_verified=True).order_by("-is_current", "-end_date", "-start_date", "id")
    )
    if not edus:
        return "", ""
    top = edus[0]
    edu_text = " - ".join(
        p for p in [top.degree, top.field_of_study, top.institution] if (p or "").strip()
    )
    if top.is_current:
        grad = f"In progress (started {top.start_date.year})" if top.start_date else "In progress"
    elif top.end_date:
        grad = str(top.end_date.year)
    else:
        grad = ""
    return edu_text, grad


def build_application_field_mappings(
    preparation: ApplicationPreparation,
    *,
    user,
    job: CanonicalJob,
    cand: CandidateEvidenceSnapshot,
    selected_resume: Resume | None,
) -> list[ApplicationFieldMapping]:
    """Build or refresh ApplicationFieldMapping items from verified facts and explicit user overrides."""
    profile = CandidateProfile.objects.filter(user=user, is_verified=True).first()
    pref = JobPreference.objects.filter(user=user).first()

    existing_map = {
        m.field_key: m
        for m in ApplicationFieldMapping.objects.filter(preparation=preparation)
    }

    conflict_by_key: dict[str, dict[str, str]] = {}
    if selected_resume is not None:
        ext = getattr(selected_resume, "extraction", None)
        if ext and ext.reviewed_data:
            for cf in detect_profile_conflicts(ext.reviewed_data, user):
                raw_field = str(cf.get("field") or "")
                mapped_key = {
                    "contact_email": "email",
                    "city": "location",
                }.get(raw_field, raw_field)
                if mapped_key:
                    conflict_by_key[mapped_key] = cf

    edu_display, grad_display = _highest_education_info(profile)
    links_parts = []
    if profile:
        for attr, label in (("linkedin_url", "LinkedIn"), ("github_url", "GitHub"), ("portfolio_url", "Portfolio")):
            val = (getattr(profile, attr, "") or "").strip()
            if val:
                links_parts.append(f"{label}: {val}")

    location_parts = []
    if profile:
        location_parts = [
            p.strip()
            for p in (profile.city, profile.state, profile.country)
            if (p or "").strip()
        ]

    verified_email = ""
    if profile and profile.contact_email:
        verified_email = profile.contact_email.strip()
    elif getattr(user, "is_email_verified", False) and user.email:
        verified_email = user.email

    verified_skills = [s["name"] for s in (cand.technical_skills + cand.non_technical_skills)]
    exp_display = ""
    if cand.experiences or cand.internships:
        exp_display = f"{cand.work_experience_years:.1f} yrs full-time"
        if cand.internship_years > 0:
            exp_display += f", {cand.internship_years:.1f} yrs internship"
        if cand.experience_dates_incomplete:
            exp_display += " (some dates incomplete)"

    emp_history_lines = [
        f"{e.get('role_title')} @ {e.get('company')}"
        for e in (cand.experiences + cand.internships)[:5]
        if e.get("role_title") and e.get("company")
    ]
    proj_lines = [
        f"{p.get('title')}" + (f" ({', '.join(p.get('tech_stack') or [])})" if p.get("tech_stack") else "")
        for p in cand.projects[:5]
        if p.get("title")
    ]
    cert_lines = [c.get("name") for c in cand.certifications if c.get("name")]

    notice_display = ""
    if pref and pref.notice_period_days is not None:
        notice_display = "Immediate" if pref.notice_period_days == 0 else f"{pref.notice_period_days} days"

    salary_display = ""
    if pref and (pref.salary_min is not None or pref.salary_max is not None):
        cur = (pref.salary_currency or "").strip()
        s_min = str(pref.salary_min) if pref.salary_min is not None else "Open"
        s_max = str(pref.salary_max) if pref.salary_max is not None else "Open"
        salary_display = f"{cur} {s_min} - {s_max}".strip()

    raw_specs: list[dict[str, Any]] = [
        {
            "field_key": "full_name",
            "field_label": "Full Name",
            "category": "identity",
            "value": (profile.full_name.strip() if profile and profile.full_name else ""),
            "extract_key": "full_name",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "CandidateProfile.full_name",
            "is_required": True,
        },
        {
            "field_key": "email",
            "field_label": "Contact Email",
            "category": "contact",
            "value": verified_email,
            "extract_key": "contact_email",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "CandidateProfile.contact_email" if (profile and profile.contact_email) else "Account.email",
            "is_required": True,
        },
        {
            "field_key": "phone",
            "field_label": "Phone Number",
            "category": "contact",
            "value": (profile.phone.strip() if profile and profile.phone else ""),
            "extract_key": "phone",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "CandidateProfile.phone",
            "is_required": True,
        },
        {
            "field_key": "location",
            "field_label": "Location (Form Request Only)",
            "category": "location_requested",
            "value": ", ".join(location_parts),
            "extract_key": "location",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "CandidateProfile.city/state/country",
            "is_required": bool(job.location and job.location.strip()),
            "notes": "Requested by application form; excluded from resume & job scoring.",
        },
        {
            "field_key": "education_highest",
            "field_label": "Highest Education",
            "category": "education",
            "value": edu_display,
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Education (verified)",
            "is_required": True,
        },
        {
            "field_key": "graduation_year",
            "field_label": "Graduation Year / Status",
            "category": "education",
            "value": grad_display,
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Education.end_date",
            "is_required": False,
        },
        {
            "field_key": "work_experience_years",
            "field_label": "Work Experience Summary",
            "category": "experience",
            "value": exp_display,
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Experience / Internship (verified)",
            "is_required": False,
        },
        {
            "field_key": "employment_history",
            "field_label": "Employment History",
            "category": "experience",
            "value": "; ".join(emp_history_lines),
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Experience / Internship (verified)",
            "is_required": False,
        },
        {
            "field_key": "skills",
            "field_label": "Verified Skills",
            "category": "skills",
            "value": ", ".join(verified_skills[:25]),
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Skill (verified)",
            "is_required": True,
        },
        {
            "field_key": "projects",
            "field_label": "Projects",
            "category": "projects",
            "value": "; ".join(proj_lines),
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Project (verified)",
            "is_required": False,
        },
        {
            "field_key": "certifications",
            "field_label": "Certifications",
            "category": "certifications",
            "value": ", ".join(cert_lines),
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "Certification (verified)",
            "is_required": False,
        },
        {
            "field_key": "professional_links",
            "field_label": "Professional Links (LinkedIn / GitHub / Portfolio)",
            "category": "links",
            "value": " | ".join(links_parts),
            "extract_key": "linkedin_url",
            "source_type": ApplicationFieldMapping.SOURCE_CANDIDATE_PROFILE,
            "source_ref": "CandidateProfile URLs",
            "is_required": False,
        },
        {
            "field_key": "notice_period",
            "field_label": "Notice Period / Availability",
            "category": "compensation",
            "value": notice_display,
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_JOB_PREFERENCE,
            "source_ref": "JobPreference.notice_period_days",
            "is_required": False,
        },
        {
            "field_key": "expected_salary",
            "field_label": "Expected Compensation",
            "category": "compensation",
            "value": salary_display,
            "extract_key": "",
            "source_type": ApplicationFieldMapping.SOURCE_JOB_PREFERENCE,
            "source_ref": "JobPreference.salary_min/max",
            "is_required": False,
        },
    ]

    saved_items: list[ApplicationFieldMapping] = []
    order = 0

    for spec in raw_specs:
        order += 1
        key = spec["field_key"]
        existing = existing_map.get(key)
        val = (spec["value"] or "").strip()
        src_type = spec["source_type"]
        src_ref = spec["source_ref"]
        ver_status = (
            ApplicationFieldMapping.VERIFICATION_VERIFIED
            if val
            else ApplicationFieldMapping.VERIFICATION_MISSING
        )
        notes = spec.get("notes", "")

        if not val and spec["extract_key"]:
            confirmed_ext_val = _confirmed_personal_value(selected_resume, spec["extract_key"])
            if confirmed_ext_val:
                val = confirmed_ext_val
                src_type = ApplicationFieldMapping.SOURCE_EXTRACTION_CONFIRMED
                src_ref = f"ResumeExtraction (confirmed): {selected_resume.title}"
                ver_status = ApplicationFieldMapping.VERIFICATION_USER_CONFIRMED
            elif _unconfirmed_personal_hint(selected_resume, spec["extract_key"]):
                notes = (
                    notes + " Unreviewed extraction has a value; confirm it in Resume Library or enter manually."
                ).strip()

        # Preserve explicit user override when verified profile still lacks a value.
        if (
            not val
            and existing is not None
            and existing.source_type == ApplicationFieldMapping.SOURCE_USER_OVERRIDE
            and (existing.display_value or "").strip()
        ):
            val = existing.display_value.strip()
            src_type = ApplicationFieldMapping.SOURCE_USER_OVERRIDE
            src_ref = "User override on preparation"
            ver_status = ApplicationFieldMapping.VERIFICATION_USER_CONFIRMED

        if not val:
            src_type = ApplicationFieldMapping.SOURCE_MISSING

        conflict_info = conflict_by_key.get(key, {})
        requires_approval = False
        is_approved = False
        if conflict_info:
            if existing is not None and existing.source_type == ApplicationFieldMapping.SOURCE_USER_OVERRIDE and existing.is_approved:
                val = existing.display_value
                src_type = ApplicationFieldMapping.SOURCE_USER_OVERRIDE
                ver_status = ApplicationFieldMapping.VERIFICATION_USER_CONFIRMED
                is_approved = True
            else:
                ver_status = ApplicationFieldMapping.VERIFICATION_CONFLICTING
                requires_approval = True
                notes = f"Profile says '{conflict_info.get('profile_value', '')}', resume says '{conflict_info.get('resume_value', '')}'."

        item, _ = ApplicationFieldMapping.objects.update_or_create(
            preparation=preparation,
            field_key=key,
            defaults={
                "user": user,
                "field_label": spec["field_label"],
                "category": spec["category"],
                "mapped_value": {"value": val} if val else {},
                "display_value": val,
                "source_type": src_type,
                "source_reference": src_ref,
                "verification_status": ver_status,
                "is_required": bool(spec["is_required"]),
                "is_sensitive": False,
                "requires_user_approval": requires_approval,
                "is_approved": is_approved,
                "conflict_details": conflict_info,
                "notes": notes[:255],
                "display_order": order,
            },
        )
        saved_items.append(item)

    # Include sensitive declaration placeholders; only mark required when requested by the job.
    requested_sensitive = _detect_requested_sensitive_fields(job)
    for sens in SENSITIVE_FIELD_SPECS:
        order += 1
        key = sens["field_key"]
        is_req = key in requested_sensitive
        existing = existing_map.get(key)
        preserved_val = (existing.display_value or "").strip() if existing else ""
        preserved_approved = bool(existing and existing.is_approved and preserved_val)
        ver_status = (
            ApplicationFieldMapping.VERIFICATION_USER_CONFIRMED
            if preserved_approved
            else ApplicationFieldMapping.VERIFICATION_REQUIRES_APPROVAL
        )
        src_type = (
            ApplicationFieldMapping.SOURCE_USER_OVERRIDE
            if preserved_val
            else ApplicationFieldMapping.SOURCE_MISSING
        )
        item, _ = ApplicationFieldMapping.objects.update_or_create(
            preparation=preparation,
            field_key=key,
            defaults={
                "user": user,
                "field_label": sens["field_label"],
                "category": "sensitive_declaration",
                "mapped_value": {"value": preserved_val} if preserved_val else {},
                "display_value": preserved_val,
                "source_type": src_type,
                "source_reference": "Explicit user declaration" if preserved_val else "",
                "verification_status": ver_status,
                "is_required": is_req,
                "is_sensitive": True,
                "requires_user_approval": True,
                "is_approved": preserved_approved,
                "conflict_details": {},
                "notes": (sens["notes_required"] if is_req else sens["notes_optional"])[:255],
                "display_order": order,
            },
        )
        saved_items.append(item)

    return saved_items
