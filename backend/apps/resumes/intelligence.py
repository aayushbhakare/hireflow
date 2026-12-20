import copy
import re
from dataclasses import replace
from typing import Any

from apps.ai.prompts import PromptTemplate, register_prompt
from apps.ai.service import AIService
from apps.ai.types import AIResponse
from apps.ai.validation import verify_and_scrub_evidence
from apps.candidates.models import CandidateProfile

from .models import ResumeExtraction, ResumeIntelligence, sha256_text
from .parser import EMAIL_RE, GITHUB_RE, LINKEDIN_RE, PHONE_RE
from .profile_sync import detect_profile_conflicts

RESUME_ANALYSIS_PROMPT_NAME = "resume_intelligence"
RESUME_ANALYSIS_PROMPT_VERSION = "v1"
MIN_RESUME_ANALYSIS_CHARS = 40
MAX_RESUME_ANALYSIS_CHARS = 24_000


class ResumeIntelligenceError(Exception):
    pass


def _obj_list_spec(fields: dict[str, Any], *, required: list[str] | None = None, max_items: int = 20) -> dict[str, Any]:
    req = list(fields.keys()) if required is None else required
    return {
        "type": "list",
        "max_items": max_items,
        "item_schema": {
            "type": "dict",
            "schema": {
                "required": req,
                "allow_extra_fields": False,
                "fields": fields,
            },
        },
    }


def _skill_bucket_spec() -> dict[str, Any]:
    return _obj_list_spec(
        {
            "name": {"type": "str", "min_length": 1, "max_length": 80},
            "evidence": {"type": "str", "min_length": 0, "max_length": 240},
        },
        max_items=30,
    )


def _str_list_spec(max_items: int = 20, max_len: int = 200) -> dict[str, Any]:
    return {"type": "list", "max_items": max_items, "item_type": "str", "item_max_length": max_len}


def _work_entry_spec(*, include_achievements: bool = False) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "company": {"type": "str", "min_length": 0, "max_length": 160},
        "role": {"type": "str", "min_length": 0, "max_length": 160},
        "duration": {"type": "str", "min_length": 0, "max_length": 80},
        "responsibilities": _str_list_spec(max_items=12, max_len=280),
        "evidence": {"type": "str", "min_length": 0, "max_length": 280},
    }
    if include_achievements:
        fields["achievements"] = _str_list_spec(max_items=10, max_len=280)
    return _obj_list_spec(fields, max_items=15)


def _project_entry_spec() -> dict[str, Any]:
    return _obj_list_spec(
        {
            "title": {"type": "str", "min_length": 0, "max_length": 180},
            "tech_stack": _str_list_spec(max_items=15, max_len=60),
            "summary": {"type": "str", "min_length": 0, "max_length": 400},
            "evidence": {"type": "str", "min_length": 0, "max_length": 240},
        },
        max_items=15,
    )


RESUME_INTELLIGENCE_SCHEMA: dict[str, Any] = {
    "required": ["explicit_findings", "ai_observations", "confirmation_needed"],
    "allow_extra_fields": False,
    "fields": {
        "explicit_findings": {
            "type": "dict",
            "schema": {
                "required": [
                    "technical_skills",
                    "work_experience",
                    "internships",
                    "education",
                    "academic_projects",
                    "professional_projects",
                    "certifications",
                    "responsibilities_overview",
                    "domain_knowledge",
                    "achievements",
                    "experience_indicators",
                ],
                "allow_extra_fields": False,
                "fields": {
                    "technical_skills": {
                        "type": "dict",
                        "schema": {
                            "required": [
                                "programming_languages",
                                "frameworks_libraries",
                                "databases",
                                "tools_technologies",
                                "other_skills",
                            ],
                            "allow_extra_fields": False,
                            "fields": {
                                "programming_languages": _skill_bucket_spec(),
                                "frameworks_libraries": _skill_bucket_spec(),
                                "databases": _skill_bucket_spec(),
                                "tools_technologies": _skill_bucket_spec(),
                                "other_skills": _skill_bucket_spec(),
                            },
                        },
                    },
                    "work_experience": _work_entry_spec(include_achievements=True),
                    "internships": _work_entry_spec(include_achievements=False),
                    "education": _obj_list_spec(
                        {
                            "institution": {"type": "str", "min_length": 0, "max_length": 200},
                            "degree": {"type": "str", "min_length": 0, "max_length": 160},
                            "field_of_study": {"type": "str", "min_length": 0, "max_length": 160},
                            "duration": {"type": "str", "min_length": 0, "max_length": 80},
                            "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                        },
                        max_items=12,
                    ),
                    "academic_projects": _project_entry_spec(),
                    "professional_projects": _project_entry_spec(),
                    "certifications": _obj_list_spec(
                        {
                            "name": {"type": "str", "min_length": 1, "max_length": 180},
                            "issuer": {"type": "str", "min_length": 0, "max_length": 180},
                            "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                        },
                        max_items=20,
                    ),
                    "responsibilities_overview": _str_list_spec(max_items=15, max_len=280),
                    "domain_knowledge": _str_list_spec(max_items=15, max_len=120),
                    "achievements": _str_list_spec(max_items=15, max_len=280),
                    "experience_indicators": {
                        "type": "dict",
                        "schema": {
                            "required": ["stated_experience", "inferred_level", "evidence"],
                            "allow_extra_fields": False,
                            "fields": {
                                "stated_experience": {"type": "str", "min_length": 0, "max_length": 80},
                                "inferred_level": {
                                    "type": "str",
                                    "choices": ["fresher", "junior", "mid", "senior", "lead", "unknown"],
                                },
                                "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                            },
                        },
                    },
                },
            },
        },
        "ai_observations": {
            "type": "dict",
            "schema": {
                "required": [
                    "professional_summary",
                    "technical_strengths",
                    "experience_summary",
                    "project_summary",
                    "education_summary",
                    "potential_skill_gaps",
                    "missing_or_unclear_info",
                    "improvement_areas",
                    "completeness_assessment",
                ],
                "allow_extra_fields": False,
                "fields": {
                    "professional_summary": {"type": "str", "min_length": 0, "max_length": 1200},
                    "technical_strengths": _obj_list_spec(
                        {
                            "strength": {"type": "str", "min_length": 1, "max_length": 200},
                            "basis": {"type": "str", "choices": ["explicit", "inferred"]},
                            "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                        },
                        max_items=15,
                    ),
                    "experience_summary": {"type": "str", "min_length": 0, "max_length": 800},
                    "project_summary": {"type": "str", "min_length": 0, "max_length": 800},
                    "education_summary": {"type": "str", "min_length": 0, "max_length": 600},
                    "potential_skill_gaps": _str_list_spec(max_items=15, max_len=240),
                    "missing_or_unclear_info": _str_list_spec(max_items=15, max_len=240),
                    "improvement_areas": _str_list_spec(max_items=15, max_len=280),
                    "completeness_assessment": {
                        "type": "dict",
                        "schema": {
                            "required": ["level", "notes"],
                            "allow_extra_fields": False,
                            "fields": {
                                "level": {"type": "str", "choices": ["high", "medium", "low", "incomplete"]},
                                "notes": {"type": "str", "min_length": 0, "max_length": 600},
                            },
                        },
                    },
                },
            },
        },
        "confirmation_needed": _obj_list_spec(
            {
                "item": {"type": "str", "min_length": 1, "max_length": 200},
                "section": {"type": "str", "min_length": 1, "max_length": 60},
                "reason": {"type": "str", "min_length": 1, "max_length": 300},
            },
            max_items=20,
        ),
    },
}


RESUME_SYSTEM_INSTRUCTION = """You analyze redacted resume text for HireFlow and return ONLY a valid JSON object matching the exact schema below.

Rules:
1. Extract only facts supported by the resume text. NEVER invent skills, degrees, dates, metrics, or employers.
2. When details are missing, return "" for strings, [] for lists, and "unknown" for inferred_level.
3. Put strictly extracted facts with short supporting text snippets under "explicit_findings".
4. Put AI synthesis, strengths (basis must be "explicit" or "inferred"), gaps, improvement suggestions, and completeness notes (level must be "high", "medium", "low", or "incomplete") under "ai_observations".
5. Put ambiguous dates, unclear roles, or unverified claims under "confirmation_needed".
6. Output raw JSON only with NO extra keys and match EVERY object shape inside arrays exactly:
{
  "explicit_findings": {
    "technical_skills": {
      "programming_languages": [{"name": "Python", "evidence": "quote"}],
      "frameworks_libraries": [{"name": "Django", "evidence": "quote"}],
      "databases": [{"name": "PostgreSQL", "evidence": "quote"}],
      "tools_technologies": [{"name": "Docker", "evidence": "quote"}],
      "other_skills": [{"name": "REST APIs", "evidence": "quote"}]
    },
    "work_experience": [{"company": "str", "role": "str", "duration": "str", "responsibilities": ["str"], "achievements": ["str"], "evidence": "quote"}],
    "internships": [{"company": "str", "role": "str", "duration": "str", "responsibilities": ["str"], "evidence": "quote"}],
    "education": [{"institution": "str", "degree": "str", "field_of_study": "str", "duration": "str", "evidence": "quote"}],
    "academic_projects": [{"title": "str", "tech_stack": ["str"], "summary": "str", "evidence": "quote"}],
    "professional_projects": [{"title": "str", "tech_stack": ["str"], "summary": "str", "evidence": "quote"}],
    "certifications": [{"name": "str", "issuer": "str", "evidence": "quote"}],
    "responsibilities_overview": ["str"],
    "domain_knowledge": ["str"],
    "achievements": ["str"],
    "experience_indicators": {"stated_experience": "str", "inferred_level": "fresher|junior|mid|senior|lead|unknown", "evidence": "quote"}
  },
  "ai_observations": {
    "professional_summary": "str",
    "technical_strengths": [{"strength": "str", "basis": "explicit|inferred", "evidence": "quote"}],
    "experience_summary": "str",
    "project_summary": "str",
    "education_summary": "str",
    "potential_skill_gaps": ["str"],
    "missing_or_unclear_info": ["str"],
    "improvement_areas": ["str"],
    "completeness_assessment": {"level": "high|medium|low|incomplete", "notes": "str"}
  },
  "confirmation_needed": [{"item": "str", "section": "str", "reason": "str"}]
}"""


def register_resume_prompts() -> None:
    register_prompt(
        PromptTemplate(
            name=RESUME_ANALYSIS_PROMPT_NAME,
            version=RESUME_ANALYSIS_PROMPT_VERSION,
            system_instruction=RESUME_SYSTEM_INSTRUCTION,
            user_template=(
                "Analyze this redacted resume text into the structured HireFlow JSON format.\n"
                "Keep supporting evidence concise (under 200 chars each).\n\n"
                "{{resume_text}}"
            ),
            response_schema=RESUME_INTELLIGENCE_SCHEMA,
            allow_fallback=True,
            cacheable=True,
            max_output_tokens=3072,
            temperature=0.0,
            max_input_chars=MAX_RESUME_ANALYSIS_CHARS + 1000,
        )
    )


register_resume_prompts()


def redact_resume_pii(
    raw_text: str,
    extraction: ResumeExtraction | None = None,
    *,
    user=None,
    profile: CandidateProfile | None = None,
) -> str:
    """Strip direct contact identifiers before sending resume text to external AI."""
    redacted = EMAIL_RE.sub("[REDACTED_EMAIL]", raw_text or "")
    redacted = PHONE_RE.sub("[REDACTED_PHONE]", redacted)
    redacted = LINKEDIN_RE.sub("[REDACTED_LINKEDIN]", redacted)
    redacted = GITHUB_RE.sub("[REDACTED_GITHUB]", redacted)

    if profile is None and user is not None:
        profile = CandidateProfile.objects.filter(user=user).first()

    personal_sources: list[dict[str, Any]] = []
    if extraction is not None:
        for attr in ("reviewed_data", "extracted_data"):
            data = getattr(extraction, attr, None)
            if isinstance(data, dict) and isinstance(data.get("personal"), dict):
                personal_sources.append(data["personal"])

    if profile is not None:
        personal_sources.append(
            {
                "full_name": profile.full_name,
                "contact_email": profile.contact_email,
                "phone": profile.phone,
                "location": ", ".join(p for p in (profile.city, profile.state, profile.country) if p),
                "linkedin_url": profile.linkedin_url,
                "github_url": profile.github_url,
                "portfolio_url": profile.portfolio_url,
                "other_url": profile.other_url,
            }
        )
    if user is not None and getattr(user, "email", ""):
        personal_sources.append({"contact_email": user.email})

    for personal in personal_sources:
        for field_name, placeholder in (
            ("full_name", "[CANDIDATE_NAME]"),
            ("contact_email", "[REDACTED_EMAIL]"),
            ("phone", "[REDACTED_PHONE]"),
            ("location", "[REDACTED_LOCATION]"),
            ("linkedin_url", "[REDACTED_LINKEDIN]"),
            ("github_url", "[REDACTED_GITHUB]"),
            ("portfolio_url", "[REDACTED_URL]"),
            ("other_url", "[REDACTED_URL]"),
        ):
            val = str(personal.get(field_name) or "").strip()
            if len(val) >= 3:
                redacted = re.sub(re.escape(val), placeholder, redacted, flags=re.IGNORECASE)
        full_name = str(personal.get("full_name") or "").strip()
        for part in re.split(r"[\s,]+", full_name):
            part_clean = part.strip(" .'-")
            if len(part_clean) >= 4:
                redacted = re.sub(
                    rf"(?<![A-Za-z0-9]){re.escape(part_clean)}(?![A-Za-z0-9])",
                    "[CANDIDATE_NAME]",
                    redacted,
                    flags=re.IGNORECASE,
                )

    redacted = re.sub(r"\n{3,}", "\n\n", redacted).strip()
    if len(redacted) > MAX_RESUME_ANALYSIS_CHARS:
        redacted = redacted[:MAX_RESUME_ANALYSIS_CHARS].rstrip() + "\n[TRUNCATED]"
    return redacted


RESUME_PRUNABLE_EVIDENCE_KEYS = {
    "programming_languages",
    "frameworks_libraries",
    "databases",
    "tools_technologies",
    "other_skills",
    "certifications",
}


def run_resume_intelligence(intelligence: ResumeIntelligence) -> tuple[AIResponse, str]:
    extraction = getattr(intelligence.resume, "extraction", None)
    raw_text = (extraction.raw_text or "").strip() if extraction else ""
    if len(raw_text) < MIN_RESUME_ANALYSIS_CHARS:
        raise ResumeIntelligenceError("Extracted resume text is empty or too short for AI analysis.")

    content_hash = sha256_text(raw_text)
    sanitized_text = redact_resume_pii(raw_text, extraction=extraction, user=intelligence.resume.user)
    response = AIService().execute(
        prompt_name=RESUME_ANALYSIS_PROMPT_NAME,
        prompt_version=RESUME_ANALYSIS_PROMPT_VERSION,
        inputs={"resume_text": sanitized_text},
        user=intelligence.resume.user,
    )
    cleaned_data = copy.deepcopy(response.data)
    warnings = verify_and_scrub_evidence(
        cleaned_data,
        sanitized_text,
        prunable_list_keys=RESUME_PRUNABLE_EVIDENCE_KEYS,
    )
    if warnings:
        existing_conf = list(cleaned_data.get("confirmation_needed") or [])
        seen = {(c.get("item"), c.get("section")) for c in existing_conf if isinstance(c, dict)}
        for w in warnings:
            key = (w["item"], w["path"] or "evidence")
            if key not in seen:
                existing_conf.append(
                    {
                        "item": w["item"],
                        "section": w["path"] or "evidence",
                        "reason": w["reason"],
                    }
                )
                seen.add(key)
        cleaned_data["confirmation_needed"] = existing_conf
        cleaned_data["evidence_warnings"] = warnings
    return replace(response, data=cleaned_data), content_hash


def _norm(value: str) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _collect_resume_skills(explicit: dict[str, Any]) -> dict[str, str]:
    tech = explicit.get("technical_skills") or {}
    found: dict[str, str] = {}
    for bucket in (
        "programming_languages",
        "frameworks_libraries",
        "databases",
        "tools_technologies",
        "other_skills",
    ):
        for entry in tech.get(bucket) or []:
            name = str(entry.get("name") or "").strip()
            key = _norm(name)
            if key and key not in found:
                found[key] = name
    return found


def _compare_section_maps(
    section: str,
    resume_map: dict[str, str],
    profile_map: dict[str, str],
    matching: list[dict[str, str]],
    missing_from_profile: list[dict[str, str]],
    absent_from_resume: list[dict[str, str]],
) -> None:
    for key, label in resume_map.items():
        if key in profile_map:
            matching.append({"section": section, "item": profile_map[key]})
        else:
            missing_from_profile.append({"section": section, "item": label})
    for key, label in profile_map.items():
        if key not in resume_map:
            absent_from_resume.append({"section": section, "item": label})


def compare_analysis_with_profile(
    analysis_data: dict[str, Any],
    extraction: ResumeExtraction | None,
    user,
) -> dict[str, Any]:
    """Compare completed Resume Intelligence findings against the verified CandidateProfile."""
    explicit = analysis_data.get("explicit_findings") or {}
    observations = analysis_data.get("ai_observations") or {}

    matching: list[dict[str, str]] = []
    missing_from_profile: list[dict[str, str]] = []
    absent_from_resume: list[dict[str, str]] = []
    conflicts: list[dict[str, str]] = []

    resume_skills = _collect_resume_skills(explicit)
    resume_exp = {
        _norm(f"{item.get('company', '')} {item.get('role', '')}"): (
            f"{item.get('role', '').strip()} at {item.get('company', '').strip()}".strip(" at")
        )
        for item in (explicit.get("work_experience") or [])
        if item.get("company") or item.get("role")
    }
    resume_intern = {
        _norm(f"{item.get('company', '')} {item.get('role', '')}"): (
            f"{item.get('role', '').strip()} at {item.get('company', '').strip()}".strip(" at")
        )
        for item in (explicit.get("internships") or [])
        if item.get("company") or item.get("role")
    }
    resume_edu = {
        _norm(f"{item.get('institution', '')} {item.get('degree', '')}"): (
            f"{item.get('degree', '').strip()} - {item.get('institution', '').strip()}".strip(" -")
        )
        for item in (explicit.get("education") or [])
        if item.get("institution") or item.get("degree")
    }
    resume_projects = {}
    for bucket in ("academic_projects", "professional_projects"):
        for item in (explicit.get(bucket) or []):
            title = str(item.get("title") or "").strip()
            if _norm(title):
                resume_projects[_norm(title)] = title
    resume_certs = {
        _norm(item.get("name", "")): str(item.get("name") or "").strip()
        for item in (explicit.get("certifications") or [])
        if item.get("name")
    }

    profile = (
        CandidateProfile.objects.filter(user=user)
        .prefetch_related("skills", "experiences", "internships", "educations", "projects", "certifications")
        .first()
    )

    if profile is None:
        _compare_section_maps("skills", resume_skills, {}, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("experience", resume_exp, {}, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("internships", resume_intern, {}, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("education", resume_edu, {}, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("projects", resume_projects, {}, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("certifications", resume_certs, {}, matching, missing_from_profile, absent_from_resume)
    else:
        profile_skills = {_norm(s.name): s.name for s in profile.skills.all() if s.name}
        profile_exp = {
            _norm(f"{e.company_name} {e.role_title}"): f"{e.role_title} at {e.company_name}".strip(" at")
            for e in profile.experiences.all()
        }
        profile_intern = {
            _norm(f"{e.company_name} {e.role_title}"): f"{e.role_title} at {e.company_name}".strip(" at")
            for e in profile.internships.all()
        }
        profile_edu = {
            _norm(f"{ed.institution} {ed.degree}"): f"{ed.degree} - {ed.institution}".strip(" -")
            for ed in profile.educations.all()
        }
        profile_projects = {_norm(p.title): p.title for p in profile.projects.all() if p.title}
        profile_certs = {_norm(c.name): c.name for c in profile.certifications.all() if c.name}

        _compare_section_maps("skills", resume_skills, profile_skills, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("experience", resume_exp, profile_exp, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("internships", resume_intern, profile_intern, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("education", resume_edu, profile_edu, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("projects", resume_projects, profile_projects, matching, missing_from_profile, absent_from_resume)
        _compare_section_maps("certifications", resume_certs, profile_certs, matching, missing_from_profile, absent_from_resume)

        # Surface role mismatches when company matches but role differs cleanly.
        exp_by_company = {_norm(e.company_name): e.role_title for e in profile.experiences.all() if e.company_name}
        for item in explicit.get("work_experience") or []:
            comp = _norm(item.get("company", ""))
            role = str(item.get("role") or "").strip()
            if comp and comp in exp_by_company and role and _norm(role) != _norm(exp_by_company[comp]):
                conflicts.append(
                    {
                        "field": f"experience ({item.get('company', '').strip()})",
                        "profile_value": exp_by_company[comp],
                        "resume_value": role,
                    }
                )

        if extraction is not None and isinstance(extraction.reviewed_data, dict):
            seen = {(c["field"], c["profile_value"], c["resume_value"]) for c in conflicts}
            for item in detect_profile_conflicts(extraction.reviewed_data, user):
                key = (item["field"], item["profile_value"], item["resume_value"])
                if key not in seen:
                    conflicts.append(item)

    requires_clarification: list[dict[str, str]] = list(analysis_data.get("confirmation_needed") or [])
    for unclear in observations.get("missing_or_unclear_info") or []:
        requires_clarification.append({"item": unclear, "section": "general", "reason": "Missing or unclear in resume"})
    if extraction is not None:
        for entry in extraction.uncertain_fields or []:
            if isinstance(entry, dict):
                item_label = str(entry.get("field") or "unknown")
                item_reason = str(entry.get("reason") or "Flagged uncertain during initial text extraction")
            else:
                item_label = str(entry)
                item_reason = "Flagged uncertain during initial text extraction"
            requires_clarification.append(
                {
                    "item": item_label,
                    "section": "extraction",
                    "reason": item_reason,
                }
            )

    return {
        "has_verified_profile": profile is not None,
        "matching": matching,
        "in_resume_missing_from_profile": missing_from_profile,
        "in_profile_absent_from_resume": absent_from_resume,
        "conflicts": conflicts,
        "requires_clarification": requires_clarification,
    }
