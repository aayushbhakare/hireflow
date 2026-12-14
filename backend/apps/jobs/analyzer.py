import copy
import hashlib
import re
from dataclasses import replace
from datetime import timedelta
from typing import Any

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.ai.prompts import PromptTemplate, assert_safe_inputs, register_prompt
from apps.ai.service import AIService
from apps.ai.types import AIPermanentError, AIResponse
from apps.ai.validation import verify_and_scrub_evidence

from .models import JobDescriptionAnalysis

JD_ANALYSIS_PROMPT_NAME = "job_description_analysis"
JD_ANALYSIS_PROMPT_VERSION = "v1"
MIN_JD_CHARS = 30
MAX_JD_CHARS = 25_000
STALE_JOB_TASK_SECONDS = 120

CLASSIFICATION_CHOICES = ["mandatory", "preferred", "informational", "unknown"]
User = get_user_model()


class JobDescriptionInputError(ValueError):
    pass


def _classified_list(
    text_key: str,
    *,
    max_len: int = 240,
    max_items: int = 25,
    choices: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "type": "list",
        "max_items": max_items,
        "item_schema": {
            "type": "dict",
            "schema": {
                "required": [text_key, "classification", "evidence"],
                "allow_extra_fields": False,
                "fields": {
                    text_key: {"type": "str", "min_length": 1, "max_length": max_len},
                    "classification": {"type": "str", "choices": choices or CLASSIFICATION_CHOICES},
                    "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                },
            },
        },
    }


def _skill_list() -> dict[str, Any]:
    return {
        "type": "list",
        "max_items": 30,
        "item_schema": {
            "type": "dict",
            "schema": {
                "required": ["name", "evidence"],
                "allow_extra_fields": False,
                "fields": {
                    "name": {"type": "str", "min_length": 1, "max_length": 100},
                    "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                },
            },
        },
    }


JOB_DESCRIPTION_SCHEMA: dict[str, Any] = {
    "required": ["job_info", "technical_requirements", "other_requirements", "unknown_fields"],
    "allow_extra_fields": False,
    "fields": {
        "job_info": {
            "type": "dict",
            "schema": {
                "required": [
                    "job_title",
                    "company_name",
                    "description_summary",
                    "location",
                    "salary_range",
                    "employment_type",
                    "work_arrangement",
                    "experience_requirement",
                    "education_requirements",
                ],
                "allow_extra_fields": False,
                "fields": {
                    "job_title": {"type": "str", "min_length": 0, "max_length": 160},
                    "company_name": {"type": "str", "min_length": 0, "max_length": 160},
                    "description_summary": {"type": "str", "min_length": 0, "max_length": 1200},
                    "location": {"type": "str", "min_length": 0, "max_length": 160},
                    "salary_range": {
                        "type": "dict",
                        "schema": {
                            "required": ["text", "status", "evidence"],
                            "allow_extra_fields": False,
                            "fields": {
                                "text": {"type": "str", "min_length": 0, "max_length": 160},
                                "status": {"type": "str", "choices": ["stated", "unknown"]},
                                "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                            },
                        },
                    },
                    "employment_type": {
                        "type": "dict",
                        "schema": {
                            "required": ["value", "evidence"],
                            "allow_extra_fields": False,
                            "fields": {
                                "value": {
                                    "type": "str",
                                    "choices": [
                                        "full_time",
                                        "part_time",
                                        "contract",
                                        "internship",
                                        "freelance",
                                        "other",
                                        "unknown",
                                    ],
                                },
                                "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                            },
                        },
                    },
                    "work_arrangement": {
                        "type": "dict",
                        "schema": {
                            "required": ["value", "evidence"],
                            "allow_extra_fields": False,
                            "fields": {
                                "value": {"type": "str", "choices": ["remote", "hybrid", "onsite", "unknown"]},
                                "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                            },
                        },
                    },
                    "experience_requirement": {
                        "type": "dict",
                        "schema": {
                            "required": ["summary", "classification", "evidence"],
                            "allow_extra_fields": False,
                            "fields": {
                                "summary": {"type": "str", "min_length": 0, "max_length": 160},
                                "classification": {"type": "str", "choices": CLASSIFICATION_CHOICES},
                                "evidence": {"type": "str", "min_length": 0, "max_length": 240},
                            },
                        },
                    },
                    "education_requirements": _classified_list("requirement", max_len=200, max_items=10),
                },
            },
        },
        "technical_requirements": {
            "type": "dict",
            "schema": {
                "required": [
                    "programming_languages",
                    "frameworks",
                    "databases",
                    "tools",
                    "required_skills",
                    "preferred_skills",
                ],
                "allow_extra_fields": False,
                "fields": {
                    "programming_languages": _classified_list("name", max_len=80),
                    "frameworks": _classified_list("name", max_len=80),
                    "databases": _classified_list("name", max_len=80),
                    "tools": _classified_list("name", max_len=80),
                    "required_skills": _skill_list(),
                    "preferred_skills": _skill_list(),
                },
            },
        },
        "other_requirements": {
            "type": "dict",
            "schema": {
                "required": [
                    "responsibilities",
                    "required_qualifications",
                    "preferred_qualifications",
                    "certifications",
                    "domain_industry",
                    "seniority_level",
                    "additional_conditions",
                ],
                "allow_extra_fields": False,
                "fields": {
                    "responsibilities": _classified_list("text", max_len=300, max_items=25),
                    "required_qualifications": _classified_list(
                        "text",
                        max_len=300,
                        max_items=20,
                        choices=["mandatory", "unknown"],
                    ),
                    "preferred_qualifications": _classified_list(
                        "text",
                        max_len=300,
                        max_items=20,
                        choices=["preferred", "informational"],
                    ),
                    "certifications": _classified_list("name", max_len=180, max_items=15),
                    "domain_industry": {"type": "str", "min_length": 0, "max_length": 160},
                    "seniority_level": {
                        "type": "str",
                        "choices": ["fresher", "junior", "mid", "senior", "lead", "manager", "unknown"],
                    },
                    "additional_conditions": _classified_list("text", max_len=260, max_items=15),
                },
            },
        },
        "unknown_fields": {"type": "list", "max_items": 20, "item_type": "str", "item_max_length": 80},
    },
}


JD_SYSTEM_INSTRUCTION = """You extract structured job requirements for HireFlow and return ONLY a valid JSON object matching the exact schema below.

Rules:
1. Extract ONLY facts supported by the job description text. NEVER invent or infer missing salary, experience, company, degree, or work mode.
2. When details are absent or ambiguous, use "", [], or "unknown", and list those missing field names in "unknown_fields".
3. Classify every extracted item accurately as "mandatory", "preferred", "informational", or "unknown". Do NOT mark a skill as "mandatory" just because it is mentioned—require explicit mandatory wording or core-requirement context, otherwise use "preferred", "informational", or "unknown".
4. Allowed enums: salary_range.status ("stated"|"unknown"), employment_type.value ("full_time"|"part_time"|"contract"|"internship"|"freelance"|"other"|"unknown"), work_arrangement.value ("remote"|"hybrid"|"onsite"|"unknown"), seniority_level ("fresher"|"junior"|"mid"|"senior"|"lead"|"manager"|"unknown"), required_qualifications classification ("mandatory"|"unknown"), preferred_qualifications classification ("preferred"|"informational").
5. Include a short verbatim quote in "evidence" for each extracted requirement. Keep location purely factual metadata.
6. Return raw JSON only with NO extra keys and match EVERY array object shape below (use [] when none exist):
{
  "job_info": {
    "job_title": "str",
    "company_name": "str",
    "description_summary": "str",
    "location": "str",
    "salary_range": {"text": "str", "status": "stated|unknown", "evidence": "quote"},
    "employment_type": {"value": "unknown", "evidence": "quote"},
    "work_arrangement": {"value": "unknown", "evidence": "quote"},
    "experience_requirement": {"summary": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"},
    "education_requirements": [{"requirement": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}]
  },
  "technical_requirements": {
    "programming_languages": [{"name": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}],
    "frameworks": [{"name": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}],
    "databases": [{"name": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}],
    "tools": [{"name": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}],
    "required_skills": [{"name": "str", "evidence": "quote"}],
    "preferred_skills": [{"name": "str", "evidence": "quote"}]
  },
  "other_requirements": {
    "responsibilities": [{"text": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}],
    "required_qualifications": [{"text": "str", "classification": "mandatory|unknown", "evidence": "quote"}],
    "preferred_qualifications": [{"text": "str", "classification": "preferred|informational", "evidence": "quote"}],
    "certifications": [{"name": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}],
    "domain_industry": "str",
    "seniority_level": "unknown",
    "additional_conditions": [{"text": "str", "classification": "mandatory|preferred|informational|unknown", "evidence": "quote"}]
  },
  "unknown_fields": ["salary_range"]
}"""


def register_job_prompts() -> None:
    register_prompt(
        PromptTemplate(
            name=JD_ANALYSIS_PROMPT_NAME,
            version=JD_ANALYSIS_PROMPT_VERSION,
            system_instruction=JD_SYSTEM_INSTRUCTION,
            user_template=(
                "Analyze this job description text into the structured HireFlow JSON schema.\n"
                "Do not assume undisclosed details or mark optional/bonus skills as mandatory.\n\n"
                "{{job_description}}"
            ),
            response_schema=JOB_DESCRIPTION_SCHEMA,
            allow_fallback=True,
            cacheable=True,
            max_output_tokens=3072,
            temperature=0.0,
            max_input_chars=MAX_JD_CHARS + 1000,
        )
    )


register_job_prompts()


def validate_job_description_text(raw_text: str) -> str:
    if not isinstance(raw_text, str):
        raise JobDescriptionInputError("Job description must be plain text.")
    if "\x00" in raw_text:
        raise JobDescriptionInputError("Job description contains invalid binary or null bytes.")

    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = "".join(ch for ch in normalized if ch in "\n\t" or ord(ch) >= 32)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()

    if len(normalized) < MIN_JD_CHARS:
        raise JobDescriptionInputError(f"Job description must be at least {MIN_JD_CHARS} characters.")
    if len(normalized) > MAX_JD_CHARS:
        raise JobDescriptionInputError(f"Job description cannot exceed {MAX_JD_CHARS:,} characters.")
    if not re.search(r"[A-Za-z0-9]{2,}", normalized):
        raise JobDescriptionInputError("Job description does not contain readable text.")

    try:
        assert_safe_inputs({"job_description": normalized})
    except AIPermanentError as exc:
        raise JobDescriptionInputError(str(exc)) from exc

    return normalized


def hash_job_description(cleaned_text: str) -> str:
    return hashlib.sha256(cleaned_text.encode("utf-8")).hexdigest()


def request_job_analysis(
    *,
    user,
    raw_description: str,
    source_type: str = JobDescriptionAnalysis.SOURCE_PASTED,
    title_hint: str = "",
    company_hint: str = "",
    refresh: bool = False,
) -> tuple[JobDescriptionAnalysis, bool]:
    """Create or reuse a per-user JobDescriptionAnalysis entry safely without duplicate runs.

    Designed for both authenticated user submissions and future discovery connectors.
    """
    cleaned = validate_job_description_text(raw_description)
    desc_hash = hash_job_description(cleaned)
    clean_title = (title_hint or "").strip()[:160]
    clean_company = (company_hint or "").strip()[:160]
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_JOB_TASK_SECONDS)

    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        existing = (
            JobDescriptionAnalysis.objects.select_for_update()
            .filter(user=user, description_hash=desc_hash)
            .first()
        )
        if existing is not None:
            is_active = (
                existing.status in {JobDescriptionAnalysis.STATUS_PENDING, JobDescriptionAnalysis.STATUS_PROCESSING}
                and existing.updated_at >= stale_cutoff
            )
            if is_active:
                return existing, False
            if existing.status == JobDescriptionAnalysis.STATUS_COMPLETED and not refresh:
                return existing, False

            existing.status = JobDescriptionAnalysis.STATUS_PENDING
            existing.error_message = ""
            if clean_title and not existing.title_hint:
                existing.title_hint = clean_title
            if clean_company and not existing.company_hint:
                existing.company_hint = clean_company
            existing.save(update_fields=["status", "error_message", "title_hint", "company_hint", "updated_at"])
            return existing, True

        try:
            with transaction.atomic():
                analysis = JobDescriptionAnalysis.objects.create(
                    user=user,
                    source_type=source_type,
                    title_hint=clean_title,
                    company_hint=clean_company,
                    raw_description=cleaned,
                    description_hash=desc_hash,
                    status=JobDescriptionAnalysis.STATUS_PENDING,
                )
            return analysis, True
        except IntegrityError:
            existing = JobDescriptionAnalysis.objects.get(user=user, description_hash=desc_hash)
            return existing, False


JD_PRUNABLE_EVIDENCE_KEYS = {
    "programming_languages",
    "frameworks",
    "databases",
    "tools",
    "required_skills",
    "preferred_skills",
    "certifications",
}


def run_job_description_analysis(analysis: JobDescriptionAnalysis) -> AIResponse:
    cleaned = validate_job_description_text(analysis.raw_description)
    response = AIService().execute(
        prompt_name=JD_ANALYSIS_PROMPT_NAME,
        prompt_version=JD_ANALYSIS_PROMPT_VERSION,
        inputs={"job_description": cleaned},
        user=analysis.user,
    )
    cleaned_data = copy.deepcopy(response.data)
    warnings = verify_and_scrub_evidence(
        cleaned_data,
        cleaned,
        prunable_list_keys=JD_PRUNABLE_EVIDENCE_KEYS,
    )
    if warnings:
        cleaned_data["evidence_warnings"] = warnings
    return replace(response, data=cleaned_data)
