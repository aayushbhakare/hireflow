from datetime import date

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

User = get_user_model()

from apps.candidates.models import (
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Internship,
    Language,
    Project,
    Skill,
    VerifiedEntryModel,
)
from apps.candidates.serializers import CandidateProfileSerializer


def _digits(value: str) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def detect_profile_conflicts(reviewed_data: dict, user) -> list[dict]:
    profile = CandidateProfile.objects.filter(user=user).first()
    if profile is None or not reviewed_data:
        return []

    conflicts: list[dict] = []
    personal = reviewed_data.get("personal") or {}

    comparisons = [
        ("full_name", profile.full_name, personal.get("full_name", "")),
        ("city", profile.city, personal.get("location", "")),
        ("contact_email", profile.contact_email or user.email, personal.get("contact_email", "")),
        ("linkedin_url", profile.linkedin_url, personal.get("linkedin_url", "")),
        ("github_url", profile.github_url, personal.get("github_url", "")),
        ("summary", profile.summary, reviewed_data.get("summary", "")),
    ]
    for field_name, profile_val, resume_val in comparisons:
        p_clean = str(profile_val or "").strip()
        r_clean = str(resume_val or "").strip()
        if p_clean and r_clean and p_clean.lower() != r_clean.lower():
            conflicts.append(
                {
                    "section": "personal",
                    "field": field_name,
                    "profile_value": p_clean,
                    "resume_value": r_clean,
                }
            )

    p_phone = str(profile.phone or "").strip()
    r_phone = str(personal.get("phone") or "").strip()
    if p_phone and r_phone and _digits(p_phone) != _digits(r_phone):
        conflicts.append(
            {
                "section": "personal",
                "field": "phone",
                "profile_value": p_phone,
                "resume_value": r_phone,
            }
        )

    return conflicts


def _parse_iso_date(value):
    if not value:
        return None
    if hasattr(value, "year"):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        return None


def confirm_resume_to_profile(
    user,
    extraction,
    *,
    personal_fields: list[str],
    sections: list[str],
    overwrite_existing: bool = False,
) -> dict:
    data = extraction.reviewed_data or {}
    personal = data.get("personal") or {}

    personal_values = {
        "full_name": str(personal.get("full_name") or "").strip(),
        "phone": str(personal.get("phone") or "").strip(),
        "contact_email": str(personal.get("contact_email") or "").strip(),
        "city": str(personal.get("location") or "").strip(),
        "linkedin_url": str(personal.get("linkedin_url") or "").strip(),
        "github_url": str(personal.get("github_url") or "").strip(),
        "summary": str(data.get("summary") or "").strip(),
    }

    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        profile = CandidateProfile.objects.filter(user=user).first()
        created_profile = False
        updated_fields: list[str] = []
        skipped_existing: list[str] = []

        if profile is None:
            full_name = personal_values["full_name"] if "full_name" in personal_fields else ""
            if not full_name:
                raise ValidationError(
                    {"personal_fields": "Confirm 'full_name' from the resume or create your candidate profile first."}
                )
            create_payload = {
                field: personal_values[field]
                for field in personal_fields
                if field in personal_values and personal_values[field]
            }
            serializer = CandidateProfileSerializer(data=create_payload)
            serializer.is_valid(raise_exception=True)
            profile = serializer.save(
                user=user,
                source=VerifiedEntryModel.SOURCE_USER,
                is_verified=True,
            )
            created_profile = True
            updated_fields = sorted(create_payload.keys())
        else:
            update_payload = {}
            for field in personal_fields:
                new_val = personal_values.get(field, "")
                if not new_val:
                    continue
                current_val = (getattr(profile, field, "") or "").strip()
                if current_val and not overwrite_existing:
                    if current_val.lower() != new_val.lower():
                        skipped_existing.append(field)
                    continue
                if current_val != new_val:
                    update_payload[field] = new_val
            if update_payload:
                serializer = CandidateProfileSerializer(profile, data=update_payload, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save(source=VerifiedEntryModel.SOURCE_USER, is_verified=True)
                updated_fields = sorted(update_payload.keys())

        added_counts: dict[str, int] = {}
        skipped_incomplete: dict[str, int] = {}

        if "technical_skills" in sections:
            added_counts["technical_skills"] = _sync_skills(
                profile, data.get("technical_skills", []), Skill.CATEGORY_TECHNICAL
            )
        if "non_technical_skills" in sections:
            added_counts["non_technical_skills"] = _sync_skills(
                profile, data.get("non_technical_skills", []), Skill.CATEGORY_NON_TECHNICAL
            )
        if "languages" in sections:
            added_counts["languages"] = _sync_languages(profile, data.get("languages", []))
        if "education" in sections:
            added, skipped = _sync_education(profile, data.get("education", []))
            added_counts["education"] = added
            if skipped:
                skipped_incomplete["education"] = skipped
        if "experience" in sections:
            added, skipped = _sync_work_history(Experience, profile, data.get("experience", []))
            added_counts["experience"] = added
            if skipped:
                skipped_incomplete["experience"] = skipped
        if "internships" in sections:
            added, skipped = _sync_work_history(Internship, profile, data.get("internships", []))
            added_counts["internships"] = added
            if skipped:
                skipped_incomplete["internships"] = skipped
        if "projects" in sections:
            added, skipped = _sync_projects(profile, data.get("projects", []))
            added_counts["projects"] = added
            if skipped:
                skipped_incomplete["projects"] = skipped
        if "certifications" in sections:
            added, skipped = _sync_certifications(profile, data.get("certifications", []))
            added_counts["certifications"] = added
            if skipped:
                skipped_incomplete["certifications"] = skipped

        extraction.is_user_reviewed = True
        extraction.confirmed_at = timezone.now()
        extraction.confirmed_sections = sorted(
            set(extraction.confirmed_sections or []) | set(personal_fields) | set(sections)
        )
        extraction.save(update_fields=["is_user_reviewed", "confirmed_at", "confirmed_sections", "updated_at"])

    return {
        "created_profile": created_profile,
        "updated_fields": updated_fields,
        "skipped_existing": skipped_existing,
        "added_counts": added_counts,
        "skipped_incomplete": skipped_incomplete,
        "confirmed_at": extraction.confirmed_at.isoformat(),
    }


def _sync_skills(profile: CandidateProfile, items: list, category: str) -> int:
    added = 0
    for item in items:
        name = (item.get("name") if isinstance(item, dict) else str(item)).strip()[:100]
        if not name or Skill.objects.filter(profile=profile, name__iexact=name).exists():
            continue
        Skill.objects.create(
            profile=profile,
            name=name,
            category=category,
            source=VerifiedEntryModel.SOURCE_USER,
            is_verified=True,
        )
        added += 1
    return added


def _sync_languages(profile: CandidateProfile, items: list) -> int:
    valid_proficiencies = {choice[0] for choice in Language.PROFICIENCY_CHOICES}
    added = 0
    for item in items:
        if isinstance(item, dict):
            name = (item.get("name") or "").strip()[:80]
            prof = (item.get("proficiency") or "conversational").strip().lower()
        else:
            name = str(item).strip()[:80]
            prof = "conversational"
        if prof not in valid_proficiencies:
            prof = "conversational"
        if not name or Language.objects.filter(profile=profile, name__iexact=name).exists():
            continue
        Language.objects.create(
            profile=profile,
            name=name,
            proficiency=prof,
            source=VerifiedEntryModel.SOURCE_USER,
            is_verified=True,
        )
        added += 1
    return added


def _sync_education(profile: CandidateProfile, items: list[dict]) -> tuple[int, int]:
    added = 0
    skipped = 0
    for item in items:
        institution = (item.get("institution") or "").strip()[:200]
        degree = (item.get("degree") or "").strip()[:150]
        if not institution or not degree:
            skipped += 1
            continue
        if Education.objects.filter(profile=profile, institution__iexact=institution, degree__iexact=degree).exists():
            continue
        is_current = bool(item.get("is_current", False))
        start_date = _parse_iso_date(item.get("start_date"))
        end_date = None if is_current else _parse_iso_date(item.get("end_date"))
        if start_date and end_date and end_date < start_date:
            skipped += 1
            continue
        Education.objects.create(
            profile=profile,
            institution=institution,
            degree=degree,
            field_of_study=(item.get("field_of_study") or "").strip()[:150],
            start_date=start_date,
            end_date=end_date,
            is_current=is_current,
            grade=(item.get("grade") or "").strip()[:50],
            source=VerifiedEntryModel.SOURCE_USER,
            is_verified=True,
        )
        added += 1
    return added, skipped


def _sync_work_history(model_cls, profile: CandidateProfile, items: list[dict]) -> tuple[int, int]:
    added = 0
    skipped = 0
    for item in items:
        company = (item.get("company_name") or "").strip()[:200]
        role = (item.get("role_title") or "").strip()[:150]
        if not company or not role:
            skipped += 1
            continue
        if model_cls.objects.filter(profile=profile, company_name__iexact=company, role_title__iexact=role).exists():
            continue
        is_current = bool(item.get("is_current", False))
        start_date = _parse_iso_date(item.get("start_date"))
        end_date = None if is_current else _parse_iso_date(item.get("end_date"))
        if start_date and end_date and end_date < start_date:
            skipped += 1
            continue
        model_cls.objects.create(
            profile=profile,
            company_name=company,
            role_title=role,
            location=(item.get("location") or "").strip()[:150],
            start_date=start_date,
            end_date=end_date,
            is_current=is_current,
            description=(item.get("description") or "").strip(),
            source=VerifiedEntryModel.SOURCE_USER,
            is_verified=True,
        )
        added += 1
    return added, skipped


def _sync_projects(profile: CandidateProfile, items: list[dict]) -> tuple[int, int]:
    added = 0
    skipped = 0
    for item in items:
        title = (item.get("title") or "").strip()[:200]
        if not title:
            skipped += 1
            continue
        if Project.objects.filter(profile=profile, title__iexact=title).exists():
            continue
        tech_stack = [str(t).strip()[:60] for t in (item.get("tech_stack") or []) if str(t).strip()][:30]
        Project.objects.create(
            profile=profile,
            title=title,
            role=(item.get("role") or "").strip()[:150],
            description=(item.get("description") or "").strip(),
            tech_stack=tech_stack,
            source=VerifiedEntryModel.SOURCE_USER,
            is_verified=True,
        )
        added += 1
    return added, skipped


def _sync_certifications(profile: CandidateProfile, items: list[dict]) -> tuple[int, int]:
    added = 0
    skipped = 0
    for item in items:
        name = (item.get("name") or "").strip()[:200]
        issuer = (item.get("issuing_organization") or "").strip()[:200]
        if not name or not issuer:
            skipped += 1
            continue
        if Certification.objects.filter(
            profile=profile, name__iexact=name, issuing_organization__iexact=issuer
        ).exists():
            continue
        Certification.objects.create(
            profile=profile,
            name=name,
            issuing_organization=issuer,
            issue_date=_parse_iso_date(item.get("issue_date")),
            does_not_expire=bool(item.get("does_not_expire", False)),
            source=VerifiedEntryModel.SOURCE_USER,
            is_verified=True,
        )
        added += 1
    return added, skipped
