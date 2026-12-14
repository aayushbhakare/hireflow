from dataclasses import dataclass, field
from datetime import date
import hashlib
import json
import re
from typing import Any

from django.utils import timezone

from apps.candidates.models import (
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Internship,
    Language,
    Project,
    Skill,
)
from apps.preferences.models import JobPreference
from apps.resumes.models import Resume, ResumeIntelligence
from apps.resumes.profile_sync import detect_profile_conflicts

from .models import CanonicalJob, JobDescriptionAnalysis

SKILL_ALIASES: dict[str, str] = {
    "py": "python",
    "python3": "python",
    "python 3": "python",
    "js": "javascript",
    "ecmascript": "javascript",
    "es6": "javascript",
    "ts": "typescript",
    "postgres": "postgresql",
    "psql": "postgresql",
    "drf": "django rest framework",
    "django rest": "django rest framework",
    "reactjs": "react",
    "react.js": "react",
    "nodejs": "node.js",
    "node": "node.js",
    "nextjs": "next.js",
    "next": "next.js",
    "vuejs": "vue.js",
    "vue": "vue.js",
    "k8s": "kubernetes",
    "amazon web services": "aws",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "cicd": "ci/cd",
    "restful": "rest api",
    "rest apis": "rest api",
    "rest": "rest api",
    "fastapi": "fastapi",
    "mongo": "mongodb",
}

DEGREE_TIER_LABELS: dict[int, str] = {
    1: "High School / Secondary",
    2: "Diploma / Associate",
    3: "Bachelor's Degree",
    4: "Master's Degree",
    5: "Doctorate / PhD",
}

CS_EQUIVALENT_FIELDS = {
    "computer science",
    "computer engineering",
    "information technology",
    "software engineering",
    "informatics",
    "cs",
    "it",
    "computing",
}

STOPWORDS = {
    "and",
    "the",
    "for",
    "with",
    "that",
    "this",
    "from",
    "have",
    "will",
    "your",
    "our",
    "are",
    "must",
    "should",
    "able",
    "work",
    "team",
    "role",
    "using",
    "into",
    "such",
    "plus",
    "years",
    "year",
    "experience",
    "required",
    "preferred",
    "strong",
    "knowledge",
    "skills",
    "ability",
}


def normalize_skill_key(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(raw or "").strip().lower()).strip(".,;:()[]{}")
    if not cleaned:
        return ""
    return SKILL_ALIASES.get(cleaned, cleaned)


def text_contains_skill(text_lower: str, skill_key: str) -> bool:
    if not text_lower or not skill_key:
        return False
    # Check both canonical key and short aliases carefully with symbol-safe boundaries so 'java' never matches 'javascript'.
    candidates = {skill_key}
    for alias, canon in SKILL_ALIASES.items():
        if canon == skill_key:
            candidates.add(alias)
    for term in candidates:
        if len(term) == 1 and term not in {"c", "r"}:
            continue
        pattern = rf"(?<![a-z0-9+#.]){re.escape(term)}(?![a-z0-9+#.])"
        if re.search(pattern, text_lower):
            return True
    return False


def infer_degree_tier(text: str) -> int:
    low = f" {re.sub(r'[^a-z0-9.+ ]+', ' ', str(text or '').lower())} "
    if any(tok in low for tok in (" phd ", " ph.d ", " doctorate ", " doctoral ", " d.phil ")):
        return 5
    if any(tok in low for tok in (" master", " m.tech ", " mtech ", " m.sc ", " msc ", " m.s ", " ms ", " mba ", " mca ", " m.e ", " m.eng ")):
        return 4
    if any(tok in low for tok in (" bachelor", " b.tech ", " btech ", " b.e ", " be ", " b.sc ", " bsc ", " b.s ", " bs ", " bca ", " b.eng ", " undergraduate ", " university degree ")):
        return 3
    if any(tok in low for tok in (" associate ", " diploma ", " polytechnic ")):
        return 2
    if any(tok in low for tok in (" high school ", " secondary ", " 12th ", " 10+2 ", " hsc ", " ged ")):
        return 1
    return 0


def meaningful_keywords(text: str) -> set[str]:
    tokens = re.findall(r"[a-z][a-z0-9+#.-]{2,}", str(text or "").lower())
    return {tok for tok in tokens if tok not in STOPWORDS}


def merged_duration_years(records: list[dict[str, Any]]) -> tuple[float, bool]:
    today = timezone.localdate()
    intervals: list[tuple[date, date]] = []
    incomplete_dates = False
    for rec in records:
        start = rec.get("start_date")
        end = rec.get("end_date")
        is_current = bool(rec.get("is_current"))
        if not start:
            incomplete_dates = True
            continue
        resolved_end = today if is_current else end
        if not resolved_end:
            incomplete_dates = True
            continue
        if resolved_end >= start:
            intervals.append((start, resolved_end))

    if not intervals:
        return 0.0, incomplete_dates

    intervals.sort(key=lambda item: item[0])
    merged: list[tuple[date, date]] = [intervals[0]]
    for cur_start, cur_end in intervals[1:]:
        prev_start, prev_end = merged[-1]
        if cur_start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, cur_end))
        else:
            merged.append((cur_start, cur_end))

    total_days = sum((end - start).days + 1 for start, end in merged)
    return round(total_days / 365.25, 2), incomplete_dates


@dataclass
class CandidateEvidenceSnapshot:
    has_profile: bool
    headline: str = ""
    summary: str = ""
    technical_skills: list[dict[str, Any]] = field(default_factory=list)
    non_technical_skills: list[dict[str, Any]] = field(default_factory=list)
    skill_keys: set[str] = field(default_factory=set)
    educations: list[dict[str, Any]] = field(default_factory=list)
    highest_degree_tier: int = 0
    experiences: list[dict[str, Any]] = field(default_factory=list)
    internships: list[dict[str, Any]] = field(default_factory=list)
    work_experience_years: float = 0.0
    internship_years: float = 0.0
    experience_dates_incomplete: bool = False
    projects: list[dict[str, Any]] = field(default_factory=list)
    certifications: list[dict[str, Any]] = field(default_factory=list)
    active_cert_keys: set[str] = field(default_factory=set)
    expired_cert_keys: set[str] = field(default_factory=set)
    languages: list[dict[str, Any]] = field(default_factory=list)
    verified_corpus: str = ""
    resume_observations: list[str] = field(default_factory=list)
    unverified_skill_hints: list[str] = field(default_factory=list)
    conflicts: list[dict[str, str]] = field(default_factory=list)
    profile_hash: str = ""
    resume_context_hash: str = ""


@dataclass
class JobEvidenceSnapshot:
    job: CanonicalJob
    analysis: JobDescriptionAnalysis | None
    title: str
    company_name: str
    raw_description: str
    description_status: str
    employment_type: str
    seniority: str
    work_arrangement: str
    industry: str
    salary_min: int | None
    salary_max: int | None
    salary_currency: str
    salary_text: str
    salary_status: str
    min_experience_years: float | None
    max_experience_years: float | None
    experience_text: str
    experience_classification: str
    education_requirements: list[dict[str, Any]] = field(default_factory=list)
    mandatory_skills: list[dict[str, str]] = field(default_factory=list)
    preferred_skills: list[dict[str, str]] = field(default_factory=list)
    informational_skills: list[dict[str, str]] = field(default_factory=list)
    responsibilities: list[dict[str, str]] = field(default_factory=list)
    required_qualifications: list[dict[str, str]] = field(default_factory=list)
    preferred_qualifications: list[dict[str, str]] = field(default_factory=list)
    certifications: list[dict[str, str]] = field(default_factory=list)
    additional_conditions: list[dict[str, str]] = field(default_factory=list)
    job_content_hash: str = ""


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_candidate_evidence_snapshot(user) -> CandidateEvidenceSnapshot:
    """Gather strictly verified candidate profile facts, excluding PII and location."""
    profile = CandidateProfile.objects.filter(user=user, is_verified=True).first()
    if profile is None:
        return CandidateEvidenceSnapshot(
            has_profile=False,
            profile_hash=_sha256_json({"has_profile": False}),
            resume_context_hash=compute_resume_context_hash(user),
        )

    tech_skills: list[dict[str, Any]] = []
    non_tech_skills: list[dict[str, Any]] = []
    skill_keys: set[str] = set()
    for sk in Skill.objects.filter(profile=profile, is_verified=True).order_by("name", "id"):
        entry = {
            "name": sk.name,
            "key": normalize_skill_key(sk.name),
            "proficiency": sk.proficiency,
            "years": float(sk.years_of_experience) if sk.years_of_experience is not None else None,
            "category": sk.category,
        }
        if entry["key"]:
            skill_keys.add(entry["key"])
        if sk.category == Skill.CATEGORY_TECHNICAL:
            tech_skills.append(entry)
        else:
            non_tech_skills.append(entry)

    educations = []
    max_tier = 0
    for ed in Education.objects.filter(profile=profile, is_verified=True).order_by("-is_current", "-start_date", "id"):
        tier = infer_degree_tier(f"{ed.degree} {ed.field_of_study}")
        if tier > max_tier:
            max_tier = tier
        educations.append(
            {
                "institution": ed.institution,
                "degree": ed.degree,
                "field_of_study": ed.field_of_study,
                "tier": tier,
                "is_current": ed.is_current,
                "description": ed.description,
            }
        )

    experiences = [
        {
            "company": exp.company_name,
            "role_title": exp.role_title,
            "work_mode": exp.work_mode,
            "start_date": exp.start_date,
            "end_date": exp.end_date,
            "is_current": exp.is_current,
            "description": exp.description,
        }
        for exp in Experience.objects.filter(profile=profile, is_verified=True).order_by("-is_current", "-start_date", "id")
    ]
    internships = [
        {
            "company": intern.company_name,
            "role_title": intern.role_title,
            "work_mode": intern.work_mode,
            "start_date": intern.start_date,
            "end_date": intern.end_date,
            "is_current": intern.is_current,
            "description": intern.description,
        }
        for intern in Internship.objects.filter(profile=profile, is_verified=True).order_by("-is_current", "-start_date", "id")
    ]
    work_years, work_inc = merged_duration_years(experiences)
    intern_years, intern_inc = merged_duration_years(internships)

    projects = [
        {
            "title": proj.title,
            "role": proj.role,
            "description": proj.description,
            "tech_stack": [str(t).strip() for t in (proj.tech_stack or []) if str(t).strip()],
        }
        for proj in Project.objects.filter(profile=profile, is_verified=True).order_by("-is_ongoing", "-start_date", "id")
    ]

    today = timezone.localdate()
    certifications = []
    active_certs: set[str] = set()
    expired_certs: set[str] = set()
    for cert in Certification.objects.filter(profile=profile, is_verified=True).order_by("name", "id"):
        is_expired = bool(not cert.does_not_expire and cert.expiration_date and cert.expiration_date < today)
        key = re.sub(r"\s+", " ", cert.name.strip().lower())
        if is_expired:
            expired_certs.add(key)
        else:
            active_certs.add(key)
        certifications.append(
            {
                "name": cert.name,
                "issuer": cert.issuing_organization,
                "expired": is_expired,
            }
        )

    languages = [
        {"name": lang.name, "proficiency": lang.proficiency}
        for lang in Language.objects.filter(profile=profile, is_verified=True).order_by("name", "id")
    ]

    # Collect verifiable corpus from non-PII profile text (location/city/state/country/email/phone intentionally excluded).
    corpus_parts = [profile.headline, profile.summary]
    for sk in tech_skills + non_tech_skills:
        corpus_parts.append(sk["name"])
    for ed in educations:
        corpus_parts.extend([ed["degree"], ed["field_of_study"], ed["institution"], ed["description"]])
    for exp in experiences + internships:
        corpus_parts.extend([exp["role_title"], exp["company"], exp["description"]])
    for proj in projects:
        corpus_parts.extend([proj["title"], proj["role"], proj["description"], *proj["tech_stack"]])
    for cert in certifications:
        corpus_parts.extend([cert["name"], cert["issuer"]])
    for lang in languages:
        corpus_parts.append(lang["name"])
    verified_corpus = "\n".join(str(p).strip() for p in corpus_parts if p and str(p).strip())

    # Supporting AI observations & conflict flags from non-stale ResumeIntelligence / ResumeExtraction (never treated as verified facts).
    resume_obs: list[str] = []
    unverified_skill_hints: list[str] = []
    conflicts: list[dict[str, str]] = []
    resume = (
        Resume.objects.filter(user=user, processing_status=Resume.STATUS_COMPLETED)
        .select_related("extraction", "intelligence")
        .order_by("-is_preferred", "-uploaded_at")
        .first()
    )
    if resume is not None:
        extraction = getattr(resume, "extraction", None)
        if extraction is not None and not extraction.is_user_reviewed and extraction.reviewed_data:
            raw_conf = detect_profile_conflicts(extraction.reviewed_data, user)
            for item in raw_conf:
                if item.get("field") in {"full_name", "city", "contact_email", "phone", "linkedin_url", "github_url"}:
                    continue
                conflicts.append(
                    {
                        "source": "resume_extraction",
                        "field": str(item.get("field") or ""),
                        "detail": f"Unreviewed resume text differs from profile on {item.get('field')}.",
                    }
                )
        intel = getattr(resume, "intelligence", None)
        if intel is not None and intel.status == ResumeIntelligence.STATUS_COMPLETED and not intel.is_stale:
            adata = intel.analysis_data or {}
            conf_need = adata.get("confirmation_needed") or {}
            for item in conf_need.get("conflicts") or []:
                if isinstance(item, dict):
                    conflicts.append(
                        {
                            "source": "resume_intelligence",
                            "field": str(item.get("field") or item.get("section") or "profile"),
                            "detail": str(item.get("reason") or item.get("note") or "Conflicting resume fact requires confirmation."),
                        }
                    )
            exp_findings = adata.get("explicit_findings") or {}
            ai_obs = adata.get("ai_observations") or {}
            for s in (ai_obs.get("technical_strengths") or [])[:6]:
                if isinstance(s, dict) and s.get("strength"):
                    resume_obs.append(str(s["strength"]))
            for bucket in ("programming_languages", "frameworks_libraries", "databases", "tools_technologies"):
                for item in (exp_findings.get("technical_skills") or {}).get(bucket, []) or []:
                    name = str(item.get("name") or "").strip() if isinstance(item, dict) else ""
                    if name and normalize_skill_key(name) not in skill_keys:
                        unverified_skill_hints.append(name)

    profile_hash_payload = {
        "has_profile": True,
        "headline": profile.headline,
        "summary": profile.summary,
        "tech_skills": tech_skills,
        "non_tech_skills": non_tech_skills,
        "educations": educations,
        "experiences": experiences,
        "internships": internships,
        "projects": projects,
        "certifications": certifications,
        "languages": languages,
    }

    return CandidateEvidenceSnapshot(
        has_profile=True,
        headline=profile.headline,
        summary=profile.summary,
        technical_skills=tech_skills,
        non_technical_skills=non_tech_skills,
        skill_keys=skill_keys,
        educations=educations,
        highest_degree_tier=max_tier,
        experiences=experiences,
        internships=internships,
        work_experience_years=work_years,
        internship_years=intern_years,
        experience_dates_incomplete=work_inc or (bool(internships) and intern_inc and not experiences),
        projects=projects,
        certifications=certifications,
        active_cert_keys=active_certs,
        expired_cert_keys=expired_certs,
        languages=languages,
        verified_corpus=verified_corpus,
        resume_observations=resume_obs[:8],
        unverified_skill_hints=list(dict.fromkeys(unverified_skill_hints))[:15],
        conflicts=conflicts[:10],
        profile_hash=_sha256_json(profile_hash_payload),
        resume_context_hash=compute_resume_context_hash(user),
    )


def compute_preferences_hash(pref: JobPreference | None) -> str:
    """Hash evaluation-relevant JobPreference fields while excluding location and excluded_companies."""
    if pref is None:
        return _sha256_json({"has_pref": False})
    payload = {
        "has_pref": True,
        "target_roles": sorted(str(x).strip().lower() for x in (pref.target_roles or []) if str(x).strip()),
        "salary_min": pref.salary_min,
        "salary_max": pref.salary_max,
        "salary_currency": pref.salary_currency,
        "experience_level": pref.experience_level,
        "min_experience_years": float(pref.min_experience_years) if pref.min_experience_years is not None else None,
        "max_experience_years": float(pref.max_experience_years) if pref.max_experience_years is not None else None,
        "employment_types": sorted(str(x).strip().lower() for x in (pref.employment_types or []) if str(x).strip()),
        "work_modes": sorted(str(x).strip().lower() for x in (pref.work_modes or []) if str(x).strip()),
        "preferred_industries": sorted(str(x).strip().lower() for x in (pref.preferred_industries or []) if str(x).strip()),
        "preferred_skills": sorted(str(x).strip().lower() for x in (pref.preferred_skills or []) if str(x).strip()),
        "notice_period_days": pref.notice_period_days,
        "is_active": pref.is_active,
    }
    return _sha256_json(payload)


def compute_resume_context_hash(user) -> str:
    resume = (
        Resume.objects.filter(user=user, processing_status=Resume.STATUS_COMPLETED)
        .select_related("extraction", "intelligence")
        .order_by("-is_preferred", "-uploaded_at")
        .first()
    )
    if resume is None:
        return _sha256_json({"resume_id": None})
    intel = getattr(resume, "intelligence", None)
    extraction = getattr(resume, "extraction", None)
    payload = {
        "resume_id": str(resume.id),
        "intel_status": intel.status if intel else None,
        "intel_hash": intel.content_hash if intel else "",
        "intel_updated": intel.analyzed_at.isoformat() if intel and intel.analyzed_at else "",
        "extraction_reviewed": extraction.is_user_reviewed if extraction else None,
    }
    return _sha256_json(payload)


def compute_job_content_hash(job: CanonicalJob) -> str:
    """Hash evaluation-relevant job content while excluding job location."""
    analysis = job.analysis if job.analysis_id and job.analysis.status == JobDescriptionAnalysis.STATUS_COMPLETED else None
    payload = {
        "title": job.title,
        "description_hash": job.description_hash,
        "description_status": job.description_status,
        "employment_type": job.employment_type,
        "seniority": job.seniority,
        "min_experience_years": float(job.min_experience_years) if job.min_experience_years is not None else None,
        "max_experience_years": float(job.max_experience_years) if job.max_experience_years is not None else None,
        "salary_min": job.salary_min,
        "salary_max": job.salary_max,
        "salary_currency": job.salary_currency,
        "salary_text": job.salary_text,
        "work_arrangement": job.work_arrangement,
        "industry": job.industry,
        "programming_languages": sorted(job.programming_languages or []),
        "frameworks": sorted(job.frameworks or []),
        "databases": sorted(job.databases or []),
        "tools": sorted(job.tools or []),
        "required_skills": sorted(job.required_skills or []),
        "preferred_skills": sorted(job.preferred_skills or []),
        "education_requirements": sorted(job.education_requirements or []),
        "certifications": sorted(job.certifications or []),
        "analysis_id": str(analysis.id) if analysis else None,
        "analysis_at": analysis.analyzed_at.isoformat() if analysis and analysis.analyzed_at else None,
    }
    return _sha256_json(payload)


_EXPLICIT_MANDATORY_TEXT_RE = re.compile(
    r"\b(?:must have|mandatory|compulsory|strictly required|is required|minimum of|at least \d+)\b",
    re.IGNORECASE,
)


def build_job_evidence_snapshot(job: CanonicalJob) -> JobEvidenceSnapshot:
    """Build structured job expectation evidence from CanonicalJob and validated Phase 6 JD analysis."""
    analysis = job.analysis if job.analysis_id and job.analysis.status == JobDescriptionAnalysis.STATUS_COMPLETED else None
    sdata = (analysis.structured_data or {}) if analysis else {}
    job_info = sdata.get("job_info") or {}
    tech_req = sdata.get("technical_requirements") or {}
    other_req = sdata.get("other_requirements") or {}

    raw_desc = (job.description or "").strip()

    salary_obj = job_info.get("salary_range") or {}
    salary_status = salary_obj.get("status") or ("stated" if (job.salary_min is not None or job.salary_text) else "unknown")
    salary_text = job.salary_text or (salary_obj.get("text") if salary_status == "stated" else "") or ""

    exp_obj = job_info.get("experience_requirement") or {}
    exp_cls = exp_obj.get("classification") or ("unknown" if job.min_experience_years is None else "informational")
    if exp_cls not in {"mandatory", "preferred", "informational", "unknown"}:
        exp_cls = "unknown"
    # Only enforce mandatory classification if wording is supported or JD analysis marked mandatory cleanly
    exp_evidence = str(exp_obj.get("evidence") or "")
    if exp_cls == "mandatory" and exp_evidence and _EXPLICIT_MANDATORY_TEXT_RE.search(exp_evidence) is None and "required" not in exp_evidence.lower():
        # Preserve conservative interpretation unless clear mandatory wording exists
        if "preferred" in exp_evidence.lower() or "nice to have" in exp_evidence.lower():
            exp_cls = "preferred"

    edu_reqs: list[dict[str, Any]] = []
    for item in job_info.get("education_requirements") or []:
        if not isinstance(item, dict) or not item.get("requirement"):
            continue
        req_text = str(item["requirement"]).strip()
        cls = item.get("classification") or "unknown"
        tier = infer_degree_tier(req_text)
        edu_reqs.append(
            {
                "requirement": req_text,
                "classification": cls if cls in {"mandatory", "preferred", "informational", "unknown"} else "unknown",
                "evidence": str(item.get("evidence") or req_text),
                "tier": tier,
            }
        )
    if not edu_reqs and job.education_requirements:
        for req_text in job.education_requirements:
            cleaned = str(req_text or "").strip()
            if cleaned:
                edu_reqs.append(
                    {
                        "requirement": cleaned,
                        "classification": "mandatory" if _EXPLICIT_MANDATORY_TEXT_RE.search(cleaned) else "unknown",
                        "evidence": cleaned,
                        "tier": infer_degree_tier(cleaned),
                    }
                )

    mandatory_skills: list[dict[str, str]] = []
    preferred_skills: list[dict[str, str]] = []
    informational_skills: list[dict[str, str]] = []
    seen_skill_names: set[str] = set()

    def _add_skill(name: str, cls: str, evidence: str) -> None:
        key = normalize_skill_key(name)
        if not key or key in seen_skill_names:
            return
        seen_skill_names.add(key)
        entry = {"name": name.strip(), "key": key, "evidence": evidence.strip() or name.strip()}
        if cls == "mandatory":
            mandatory_skills.append(entry)
        elif cls == "preferred":
            preferred_skills.append(entry)
        else:
            informational_skills.append(entry)

    for bucket in ("programming_languages", "frameworks", "databases", "tools"):
        for item in tech_req.get(bucket) or []:
            if isinstance(item, dict) and item.get("name"):
                cls = str(item.get("classification") or "informational")
                ev = str(item.get("evidence") or "")
                # Never treat a skill as mandatory unless explicitly marked mandatory AND backed by required/mandatory wording when quote present.
                if cls == "mandatory" and ev and not re.search(r"\b(?:must|required|mandatory|compulsory|essential|core)\b", ev, re.I):
                    cls = "informational"
                _add_skill(str(item["name"]), cls, ev)

    for item in tech_req.get("required_skills") or []:
        if isinstance(item, dict) and item.get("name"):
            ev = str(item.get("evidence") or "")
            is_strict = bool(ev and re.search(r"\b(?:must|mandatory|compulsory|strictly required)\b", ev, re.I))
            _add_skill(str(item["name"]), "mandatory" if is_strict else "informational", ev)

    for item in tech_req.get("preferred_skills") or []:
        if isinstance(item, dict) and item.get("name"):
            _add_skill(str(item["name"]), "preferred", str(item.get("evidence") or ""))

    if not seen_skill_names:
        for sk in (job.required_skills or []) + (job.programming_languages or []) + (job.frameworks or []) + (job.databases or []) + (job.tools or []):
            _add_skill(str(sk), "informational", str(sk))
        for sk in job.preferred_skills or []:
            _add_skill(str(sk), "preferred", str(sk))

    responsibilities = [
        {
            "text": str(r.get("text") or "").strip(),
            "classification": str(r.get("classification") or "informational"),
            "evidence": str(r.get("evidence") or ""),
        }
        for r in (other_req.get("responsibilities") or [])
        if isinstance(r, dict) and r.get("text")
    ]
    required_quals = [
        {
            "text": str(q.get("text") or "").strip(),
            "classification": str(q.get("classification") or "unknown"),
            "evidence": str(q.get("evidence") or ""),
        }
        for q in (other_req.get("required_qualifications") or [])
        if isinstance(q, dict) and q.get("text")
    ]
    preferred_quals = [
        {
            "text": str(q.get("text") or "").strip(),
            "classification": str(q.get("classification") or "preferred"),
            "evidence": str(q.get("evidence") or ""),
        }
        for q in (other_req.get("preferred_qualifications") or [])
        if isinstance(q, dict) and q.get("text")
    ]

    certs: list[dict[str, str]] = []
    for item in other_req.get("certifications") or []:
        if isinstance(item, dict) and item.get("name"):
            certs.append(
                {
                    "name": str(item["name"]).strip(),
                    "classification": str(item.get("classification") or "unknown"),
                    "evidence": str(item.get("evidence") or ""),
                }
            )
    if not certs and job.certifications:
        for c_name in job.certifications:
            c_clean = str(c_name or "").strip()
            if c_clean:
                certs.append({"name": c_clean, "classification": "unknown", "evidence": c_clean})

    additional_conditions = [
        {
            "text": str(a.get("text") or "").strip(),
            "classification": str(a.get("classification") or "unknown"),
            "evidence": str(a.get("evidence") or ""),
        }
        for a in (other_req.get("additional_conditions") or [])
        if isinstance(a, dict) and a.get("text")
    ]

    emp_type = job.employment_type
    if emp_type == "unknown":
        emp_type = str((job_info.get("employment_type") or {}).get("value") or "unknown")
    seniority = job.seniority
    if seniority == "unknown":
        seniority = str(other_req.get("seniority_level") or "unknown")
    work_arr = job.work_arrangement
    if work_arr == "unknown":
        work_arr = str((job_info.get("work_arrangement") or {}).get("value") or "unknown")
    industry = job.industry or str(other_req.get("domain_industry") or "")

    return JobEvidenceSnapshot(
        job=job,
        analysis=analysis,
        title=job.title,
        company_name=job.company_name,
        raw_description=raw_desc,
        description_status=job.description_status,
        employment_type=emp_type,
        seniority=seniority,
        work_arrangement=work_arr,
        industry=industry,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        salary_text=salary_text,
        salary_status=salary_status,
        min_experience_years=float(job.min_experience_years) if job.min_experience_years is not None else None,
        max_experience_years=float(job.max_experience_years) if job.max_experience_years is not None else None,
        experience_text=job.experience_text or str(exp_obj.get("summary") or ""),
        experience_classification=exp_cls,
        education_requirements=edu_reqs,
        mandatory_skills=mandatory_skills,
        preferred_skills=preferred_skills,
        informational_skills=informational_skills,
        responsibilities=responsibilities,
        required_qualifications=required_quals,
        preferred_qualifications=preferred_quals,
        certifications=certs,
        additional_conditions=additional_conditions,
        job_content_hash=compute_job_content_hash(job),
    )
