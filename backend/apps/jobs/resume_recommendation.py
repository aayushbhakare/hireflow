from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.resumes.models import Resume
from apps.resumes.profile_sync import detect_profile_conflicts

from .evaluation import compute_user_evaluation_base_state
from .evaluation_evidence import (
    CandidateEvidenceSnapshot,
    JobEvidenceSnapshot,
    _sha256_json,
    build_candidate_evidence_snapshot,
    build_job_evidence_snapshot,
    compute_job_content_hash,
    infer_degree_tier,
    meaningful_keywords,
    normalize_skill_key,
    text_contains_skill,
)
from .models import CanonicalJob, JobEvaluation, ResumeRecommendation

RECOMMENDATION_CONFIG_VERSION = "rec-v1"
STALE_REC_TASK_SECONDS = 120
MIN_SUITABLE_FIT_SCORE = 35.0

# Authoritative resume recommendation factor weights (total MUST equal 100; location is never included).
RECOMMENDATION_FACTOR_WEIGHTS: dict[str, tuple[int, str]] = {
    "technical_skills": (24, "Technical Skill Alignment"),
    "experience": (16, "Relevant Work Experience"),
    "projects": (14, "Relevant Projects & Practical Work"),
    "education": (10, "Education & Qualifications"),
    "responsibilities": (12, "Role & Responsibility Alignment"),
    "certifications": (6, "Relevant Certifications"),
    "seniority": (6, "Seniority Alignment"),
    "completeness": (6, "Resume Completeness & Clarity"),
    "evidence_freshness": (6, "Evidence Quality & Freshness"),
}


def compute_resumes_library_hash(user) -> str:
    """Hash all user resumes and extractions (excluding personal location fields)."""
    rows = []
    resumes = (
        Resume.objects.filter(user=user)
        .select_related("extraction", "intelligence")
        .order_by("id")
    )
    for res in resumes:
        ext = getattr(res, "extraction", None)
        intel = getattr(res, "intelligence", None)
        reviewed = dict(ext.reviewed_data or {}) if ext else {}
        personal = dict(reviewed.get("personal") or {})
        personal.pop("location", None)
        reviewed_clean = {**reviewed, "personal": personal} if ext else {}
        rows.append(
            {
                "id": str(res.id),
                "title": res.title,
                "processing_status": res.processing_status,
                "is_preferred": res.is_preferred,
                "updated_at": res.updated_at.isoformat() if res.updated_at else "",
                "ext_reviewed": bool(ext and ext.is_user_reviewed),
                "ext_hash": _sha256_json(reviewed_clean) if ext else "",
                "raw_hash": _sha256_json(ext.raw_text or "") if ext else "",
                "confirmed_sections": list(ext.confirmed_sections or []) if ext else [],
                "intel_status": intel.status if intel else "",
                "intel_stale": bool(intel and intel.is_stale),
                "intel_hash": intel.content_hash if intel else "",
            }
        )
    return _sha256_json(rows)


def compute_recommendation_config_hash() -> str:
    return _sha256_json(
        {
            "version": RECOMMENDATION_CONFIG_VERSION,
            "weights": RECOMMENDATION_FACTOR_WEIGHTS,
            "min_fit_score": MIN_SUITABLE_FIT_SCORE,
        }
    )


def compute_recommendation_input_state(user, job: CanonicalJob) -> dict[str, str]:
    base_eval = compute_user_evaluation_base_state(user)
    job_hash = compute_job_content_hash(job)
    resumes_hash = compute_resumes_library_hash(user)
    latest_eval = JobEvaluation.objects.filter(user=user, canonical_job=job).first()
    eval_hash = _sha256_json(
        {
            "status": latest_eval.status if latest_eval else "none",
            "eligibility": latest_eval.eligibility_status if latest_eval else "unknown",
            "suitability_score": float(latest_eval.suitability_score)
            if latest_eval and latest_eval.suitability_score is not None
            else None,
            "input_signature": latest_eval.input_signature if latest_eval else "",
        }
    )
    config_hash = compute_recommendation_config_hash()
    signature = _sha256_json(
        {
            "profile_hash": base_eval["profile_hash"],
            "resumes_hash": resumes_hash,
            "job_content_hash": job_hash,
            "evaluation_hash": eval_hash,
            "config_hash": config_hash,
        }
    )
    return {
        "profile_hash": base_eval["profile_hash"],
        "resumes_hash": resumes_hash,
        "job_content_hash": job_hash,
        "evaluation_hash": eval_hash,
        "config_hash": config_hash,
        "input_signature": signature,
    }


def _collect_resume_signals(resume: Resume, cand: CandidateEvidenceSnapshot) -> dict[str, Any]:
    ext = getattr(resume, "extraction", None)
    intel = getattr(resume, "intelligence", None)
    raw_text = (ext.raw_text if ext else "") or ""
    reviewed = (ext.reviewed_data if ext else None) or {}
    extracted = (ext.extracted_data if ext else None) or {}
    source_data = reviewed or extracted

    skills_raw: list[str] = []
    for sk_key_name in ("skills", "technical_skills", "non_technical_skills"):
        for sk in source_data.get(sk_key_name) or []:
            if isinstance(sk, dict) and sk.get("name"):
                skills_raw.append(str(sk["name"]))
            elif isinstance(sk, str) and sk.strip():
                skills_raw.append(sk.strip())

    intel_analysis = (intel.analysis_data or {}) if (intel and intel.status == "completed" and not intel.is_stale) else {}
    explicit_findings = intel_analysis.get("explicit_findings") or {}
    tech_buckets = explicit_findings.get("technical_skills")
    if isinstance(tech_buckets, dict):
        for bucket_items in tech_buckets.values():
            if isinstance(bucket_items, list):
                for item in bucket_items:
                    if isinstance(item, dict) and item.get("name"):
                        skills_raw.append(str(item["name"]))
                    elif isinstance(item, str) and item.strip():
                        skills_raw.append(item.strip())
    elif isinstance(tech_buckets, list):
        for item in tech_buckets:
            if isinstance(item, dict) and item.get("name"):
                skills_raw.append(str(item["name"]))
            elif isinstance(item, str) and item.strip():
                skills_raw.append(item.strip())

    skill_keys = {normalize_skill_key(s) for s in skills_raw if normalize_skill_key(s)}
    lower_corpus = raw_text.lower()

    experiences = source_data.get("experience") or []
    internships = source_data.get("internships") or []
    projects = source_data.get("projects") or []
    education = source_data.get("education") or []
    certifications = source_data.get("certifications") or []

    text_chunks = [
        raw_text,
        str(source_data.get("summary") or ""),
        " ".join(
            f"{e.get('role_title', '')} {e.get('title', '')} {e.get('role', '')} {e.get('company', '')} {e.get('description', '')}"
            for e in experiences
            if isinstance(e, dict)
        ),
        " ".join(
            f"{p.get('title', '')} {p.get('name', '')} {p.get('description', '')} {' '.join(p.get('tech_stack', [])) if isinstance(p.get('tech_stack'), list) else p.get('technologies', '')}"
            for p in projects
            if isinstance(p, dict)
        ),
        " ".join(
            f"{ed.get('degree', '')} {ed.get('field_of_study', '')} {ed.get('institution', '')}"
            for ed in education
            if isinstance(ed, dict)
        ),
        " ".join(
            f"{c.get('name', '') if isinstance(c, dict) else str(c)}"
            for c in certifications
        ),
    ]
    full_corpus_lower = "\n".join(c for c in text_chunks if c).lower()

    unverified_warnings: list[str] = []
    if not ext or not raw_text.strip():
        unverified_warnings.append("Resume text extraction is incomplete or missing.")
    elif not ext.is_user_reviewed:
        unverified_warnings.append(
            f"Extraction for '{resume.title}' has not been reviewed/confirmed by you yet."
        )

    unverified_skills = sorted(k for k in skill_keys if k not in cand.skill_keys)
    if unverified_skills:
        sample = ", ".join(unverified_skills[:5])
        unverified_warnings.append(
            f"Resume mentions skill(s) not verified in Candidate Profile: {sample}."
        )

    if ext and ext.reviewed_data:
        conflicts = detect_profile_conflicts(ext.reviewed_data, resume.user)
        for cf in conflicts:
            if cf.get("field") != "city":
                unverified_warnings.append(
                    f"Conflict on '{cf['field']}': profile '{cf['profile_value']}' vs resume '{cf['resume_value']}'."
                )

    max_degree_tier = 0
    for ed in education:
        if isinstance(ed, dict):
            max_degree_tier = max(
                max_degree_tier,
                infer_degree_tier(f"{ed.get('degree', '')} {ed.get('field_of_study', '')}"),
            )
    if max_degree_tier == 0 and raw_text:
        max_degree_tier = infer_degree_tier(raw_text)

    return {
        "resume": resume,
        "ext": ext,
        "intel": intel,
        "raw_text": raw_text,
        "lower_corpus": lower_corpus,
        "full_corpus_lower": full_corpus_lower,
        "source_data": source_data,
        "skill_keys": skill_keys,
        "skills_raw": skills_raw,
        "experiences": experiences,
        "internships": internships,
        "projects": projects,
        "education": education,
        "certifications": certifications,
        "max_degree_tier": max_degree_tier,
        "unverified_warnings": unverified_warnings,
    }


def _score_single_resume(
    resume: Resume,
    cand: CandidateEvidenceSnapshot,
    job_snap: JobEvidenceSnapshot,
) -> dict[str, Any]:
    sig = _collect_resume_signals(resume, cand)
    corpus_lower = sig["full_corpus_lower"]
    resume_skills = sig["skill_keys"]
    all_available_skills = resume_skills | cand.skill_keys
    verified_only_skills = cand.skill_keys

    # 1. Capability / skills alignment (weight 24). Works for both technical and non-technical roles.
    target_skills = job_snap.mandatory_skills + job_snap.preferred_skills + job_snap.informational_skills
    job_skill_keys = list(dict.fromkeys(s["key"] for s in target_skills if s.get("key")))
    non_tech_cand_keys = {normalize_skill_key(s["name"]) for s in cand.non_technical_skills if normalize_skill_key(s["name"])}
    extra_desc = f" {job_snap.raw_description[:1200]}" if (not job_skill_keys or not job_snap.responsibilities) else ""
    domain_text = (
        f"{job_snap.title} {job_snap.industry}{extra_desc} "
        + " ".join(r["text"] for r in job_snap.responsibilities[:8])
        + " "
        + " ".join(q["text"] for q in job_snap.required_qualifications[:6])
        + " "
        + " ".join(q["text"] for q in job_snap.preferred_qualifications[:6])
    )
    domain_keywords = meaningful_keywords(domain_text)
    matched_domain_kw = [kw for kw in domain_keywords if kw in corpus_lower]

    matched_resume_skills: list[str] = []
    matched_profile_only_skills: list[str] = []
    missing_skills: list[str] = []

    for sk_key in job_skill_keys:
        in_resume = sk_key in resume_skills or text_contains_skill(corpus_lower, sk_key)
        if in_resume:
            matched_resume_skills.append(sk_key)
        elif sk_key in (verified_only_skills | non_tech_cand_keys):
            matched_profile_only_skills.append(sk_key)
        else:
            missing_skills.append(sk_key)

    direct_evidence_hits = len(matched_resume_skills) + len(matched_domain_kw)
    raw_word_count = len([w for w in sig["raw_text"].split() if len(w) >= 2])
    has_meaningful_evidence = bool(
        raw_word_count >= 4
        and (
            direct_evidence_hits > 0
            or (not domain_keywords and not job_skill_keys and (resume_skills or sig["experiences"] or sig["projects"]))
        )
    )

    if job_skill_keys:
        # Credit skills highlighted directly in the resume strongly; verified profile skills count as fallback evidence.
        skill_ratio = (len(matched_resume_skills) + 0.45 * len(matched_profile_only_skills)) / len(job_skill_keys)
        skill_ratio = min(1.0, skill_ratio)
    elif domain_keywords:
        domain_ratio = min(1.0, len(matched_domain_kw) / max(1, min(len(domain_keywords), 6)))
        non_tech_bonus = 0.25 if (resume_skills or non_tech_cand_keys) and matched_domain_kw else 0.0
        skill_ratio = min(1.0, 0.75 * domain_ratio + non_tech_bonus)
    else:
        skill_ratio = 0.6 if (resume_skills or non_tech_cand_keys) else 0.2

    # 2. Experience alignment (weight 16).
    exp_count = len(sig["experiences"]) + (0.5 * len(sig["internships"]))
    exp_keywords = meaningful_keywords(f"{job_snap.title} {job_snap.experience_text}")
    exp_text = " ".join(
        f"{e.get('role_title', '')} {e.get('title', '')} {e.get('description', '')}"
        for e in (sig["experiences"] + sig["internships"])
        if isinstance(e, dict)
    ).lower() or corpus_lower
    exp_kw_hits = sum(1 for kw in exp_keywords if kw in exp_text)
    kw_ratio = min(1.0, exp_kw_hits / max(1, min(len(exp_keywords), 6))) if exp_keywords else 0.65
    if job_snap.min_experience_years and cand.work_experience_years > 0:
        duration_ratio = min(1.0, cand.work_experience_years / max(1.0, job_snap.min_experience_years))
    elif exp_count > 0 or cand.work_experience_years > 0:
        duration_ratio = 0.85
    else:
        duration_ratio = 0.25
    exp_ratio = 0.55 * kw_ratio + 0.45 * duration_ratio

    # 3. Projects & practical work alignment (weight 14).
    job_domain_kw = meaningful_keywords(
        " ".join(r["text"] for r in job_snap.responsibilities[:5]) + " " + job_snap.title
    ) | set(job_skill_keys)
    proj_text = " ".join(
        f"{p.get('title', '')} {p.get('name', '')} {p.get('description', '')} {' '.join(p.get('tech_stack', [])) if isinstance(p.get('tech_stack'), list) else p.get('technologies', '')}"
        for p in sig["projects"]
        if isinstance(p, dict)
    ).lower()
    if sig["projects"]:
        proj_hits = sum(1 for kw in job_domain_kw if kw in proj_text)
        proj_ratio = min(1.0, 0.35 + 0.65 * (proj_hits / max(1, min(len(job_domain_kw), 6))))
    elif cand.projects:
        proj_ratio = 0.45
    else:
        proj_ratio = 0.2

    # 4. Education alignment (weight 10).
    req_tiers = [int(r.get("degree_tier") or 0) for r in job_snap.education_requirements if r.get("degree_tier")]
    effective_tier = max(sig["max_degree_tier"], cand.highest_degree_tier)
    if not req_tiers:
        edu_ratio = 1.0 if effective_tier >= 3 else (0.7 if sig["education"] or cand.educations else 0.4)
    else:
        needed_tier = max(req_tiers)
        if effective_tier >= needed_tier:
            edu_ratio = 1.0
        elif effective_tier == needed_tier - 1 and effective_tier > 0:
            edu_ratio = 0.55
        elif effective_tier > 0:
            edu_ratio = 0.3
        else:
            edu_ratio = 0.15

    # 5. Role & responsibility alignment (weight 12).
    resp_kw = meaningful_keywords(
        f"{job_snap.title} " + " ".join(r["text"] for r in job_snap.responsibilities[:6])
    )
    if resp_kw:
        resp_hits = sum(1 for kw in resp_kw if kw in corpus_lower)
        resp_ratio = min(1.0, resp_hits / max(1, min(len(resp_kw), 8)))
    else:
        resp_ratio = 0.7 if len(sig["raw_text"]) > 120 else 0.4

    # 6. Certifications (weight 6).
    if job_snap.certifications:
        cert_matches = 0
        resume_cert_text = " ".join(
            str(c.get("name", "") if isinstance(c, dict) else c).lower()
            for c in sig["certifications"]
        )
        for jc in job_snap.certifications:
            cname = jc["name"].lower()
            if cname in resume_cert_text or cname in corpus_lower or any(
                cname in ck for ck in cand.active_cert_keys
            ):
                cert_matches += 1
        cert_ratio = min(1.0, cert_matches / len(job_snap.certifications))
    elif not has_meaningful_evidence:
        cert_ratio = 0.2
    else:
        cert_ratio = 1.0 if (sig["certifications"] or cand.certifications) else 0.6

    # 7. Seniority alignment (weight 6).
    sen = (job_snap.seniority or "unknown").lower()
    total_yrs = cand.work_experience_years + (0.5 * cand.internship_years)
    if not has_meaningful_evidence:
        sen_ratio = 0.2
    elif sen == "unknown":
        sen_ratio = 0.75
    elif sen in {"fresher", "junior"}:
        sen_ratio = 1.0 if total_yrs <= 3.5 else 0.75
    elif sen == "mid":
        sen_ratio = 1.0 if 1.5 <= total_yrs <= 7.0 else (0.75 if sig["experiences"] else 0.4)
    else:
        sen_ratio = 1.0 if total_yrs >= 4.0 else (0.5 if len(sig["experiences"]) >= 2 else 0.3)

    # 8. Completeness & clarity (weight 6).
    completeness_points = 0
    completeness_points += 1 if len(sig["raw_text"].strip()) >= 150 else 0
    completeness_points += 1 if sig["skill_keys"] else 0
    completeness_points += 1 if (sig["experiences"] or sig["projects"]) else 0
    completeness_points += 1 if (sig["education"] or cand.educations) else 0
    comp_ratio = completeness_points / 4.0

    # 9. Evidence quality & freshness (weight 6).
    ext = sig["ext"]
    intel = sig["intel"]
    fresh_score = 0.35
    if ext and ext.is_user_reviewed:
        fresh_score += 0.35
    if intel and intel.status == "completed" and not intel.is_stale:
        fresh_score += 0.2
    if not sig["unverified_warnings"]:
        fresh_score += 0.1
    fresh_ratio = min(1.0, fresh_score)

    ratios = {
        "technical_skills": skill_ratio,
        "experience": exp_ratio,
        "projects": proj_ratio,
        "education": edu_ratio,
        "responsibilities": resp_ratio,
        "certifications": cert_ratio,
        "seniority": sen_ratio,
        "completeness": comp_ratio,
        "evidence_freshness": fresh_ratio,
    }

    factor_scores: dict[str, Any] = {}
    total_score = 0.0
    for key, (weight, label) in RECOMMENDATION_FACTOR_WEIGHTS.items():
        r = ratios[key]
        pts = round(weight * r, 2)
        total_score += pts
        factor_scores[key] = {
            "label": label,
            "max_weight": weight,
            "match_ratio": round(r, 4),
            "awarded_points": pts,
        }

    total_score = round(min(100.0, total_score), 2)

    strengths: list[str] = []
    if matched_resume_skills:
        strengths.append(f"Highlights {len(matched_resume_skills)} target skill(s): {', '.join(matched_resume_skills[:6])}.")
    if exp_ratio >= 0.7:
        strengths.append("Relevant experience bullets align with the role title and requirements.")
    if proj_ratio >= 0.65 and sig["projects"]:
        strengths.append("Project section demonstrates relevant practical work.")
    if edu_ratio >= 0.85:
        strengths.append("Meets educational qualification criteria for the role.")

    gaps: list[str] = []
    if missing_skills:
        gaps.append(f"Missing target skills in resume & profile: {', '.join(missing_skills[:6])}.")
    if matched_profile_only_skills:
        gaps.append(
            f"Verified profile skill(s) not emphasized in this resume: {', '.join(matched_profile_only_skills[:4])}."
        )
    if exp_ratio < 0.45:
        gaps.append("Limited documented work experience relative to job expectations.")

    return {
        "resume": resume,
        "resume_id": str(resume.id),
        "title": resume.title,
        "original_filename": resume.original_filename,
        "is_preferred": resume.is_preferred,
        "is_reviewed": bool(ext and ext.is_user_reviewed),
        "fit_score": total_score,
        "factor_scores": factor_scores,
        "matched_skills": matched_resume_skills,
        "missing_skills": missing_skills,
        "profile_only_skills": matched_profile_only_skills,
        "strengths": strengths,
        "gaps": gaps,
        "has_unverified_warnings": bool(sig["unverified_warnings"]),
        "unverified_warnings": sig["unverified_warnings"],
        "available_skill_count": len(all_available_skills),
        "has_meaningful_evidence": has_meaningful_evidence,
        "direct_evidence_hits": direct_evidence_hits,
        "eligible_for_recommendation": True,
    }


def _difference_summary(cand_entry: dict[str, Any], best_entry: dict[str, Any]) -> str:
    if cand_entry["resume_id"] == best_entry["resume_id"]:
        return "Selected as best overall match for this role."
    parts: list[str] = []
    delta = round(best_entry["fit_score"] - cand_entry["fit_score"], 2)
    parts.append(f"{delta} points below '{best_entry['title']}'")
    extra_best = set(best_entry["matched_skills"]) - set(cand_entry["matched_skills"])
    extra_alt = set(cand_entry["matched_skills"]) - set(best_entry["matched_skills"])
    if extra_best:
        parts.append(f"lacks emphasized skills ({', '.join(sorted(extra_best)[:4])})")
    if extra_alt:
        parts.append(f"adds ({', '.join(sorted(extra_alt)[:3])})")
    return "; ".join(parts) + "."


def run_resume_recommendation(rec: ResumeRecommendation) -> ResumeRecommendation:
    """Evaluate all approved resumes in user's Resume Library for a job (excluding location)."""
    user = rec.user
    job = rec.canonical_job
    cand = build_candidate_evidence_snapshot(user)
    job_snap = build_job_evidence_snapshot(job)
    input_state = compute_recommendation_input_state(user, job)

    resumes = list(
        Resume.objects.filter(user=user)
        .select_related("extraction", "intelligence")
        .order_by("-is_preferred", "-updated_at", "id")
    )

    excluded_alternatives: list[dict[str, Any]] = []
    scored_candidates: list[dict[str, Any]] = []

    for res in resumes:
        ext = getattr(res, "extraction", None)
        if res.processing_status != Resume.STATUS_COMPLETED:
            excluded_alternatives.append(
                {
                    "resume_id": str(res.id),
                    "title": res.title,
                    "is_preferred": res.is_preferred,
                    "eligible_for_recommendation": False,
                    "processing_status": res.processing_status,
                    "fit_score": None,
                    "reason": f"Excluded because processing status is '{res.processing_status}'. Only completed resumes can be recommended.",
                }
            )
            continue
        if ext is None or not (ext.raw_text or "").strip():
            excluded_alternatives.append(
                {
                    "resume_id": str(res.id),
                    "title": res.title,
                    "is_preferred": res.is_preferred,
                    "eligible_for_recommendation": False,
                    "processing_status": res.processing_status,
                    "fit_score": None,
                    "reason": "Excluded because extracted text is empty.",
                }
            )
            continue

        scored_candidates.append(_score_single_resume(res, cand, job_snap))

    if not scored_candidates:
        explanation = (
            "No completed, readable resume is available in your Resume Library. "
            "Upload and process a PDF or DOCX resume before selecting one for this job."
        )
        rec.recommended_resume = None
        rec.status = ResumeRecommendation.STATUS_COMPLETED
        rec.outcome = ResumeRecommendation.OUTCOME_NO_SUITABLE
        rec.fit_score = None
        rec.recommendation_explanation = explanation
        rec.factor_scores = {}
        rec.strengths = []
        rec.gaps = ["No processed resume available in Resume Library."]
        rec.alternatives = excluded_alternatives
        rec.has_unverified_warnings = False
        rec.unverified_warnings = []
        rec.error_message = ""
        rec.profile_hash = input_state["profile_hash"]
        rec.resumes_hash = input_state["resumes_hash"]
        rec.job_content_hash = input_state["job_content_hash"]
        rec.evaluation_hash = input_state["evaluation_hash"]
        rec.config_hash = input_state["config_hash"]
        rec.input_signature = input_state["input_signature"]
        rec.evaluated_at = timezone.now()
        rec.save()
        return rec

    scored_candidates.sort(
        key=lambda item: (
            item["fit_score"],
            1 if item["is_reviewed"] else 0,
            0 if item["has_unverified_warnings"] else 1,
            1 if item["is_preferred"] else 0,
        ),
        reverse=True,
    )

    best = scored_candidates[0]
    alternatives: list[dict[str, Any]] = []
    for item in scored_candidates:
        alternatives.append(
            {
                "resume_id": item["resume_id"],
                "title": item["title"],
                "is_preferred": item["is_preferred"],
                "is_reviewed": item["is_reviewed"],
                "eligible_for_recommendation": True,
                "fit_score": item["fit_score"],
                "matched_skills": item["matched_skills"],
                "missing_skills": item["missing_skills"],
                "has_unverified_warnings": item["has_unverified_warnings"],
                "unverified_warnings": item["unverified_warnings"],
                "difference_summary": _difference_summary(item, best),
            }
        )
    alternatives.extend(excluded_alternatives)

    # Reject recommending a resume when explicit mandatory skills have zero overlap, no meaningful role evidence exists, or fit falls below minimum viability.
    mandatory_skills = [s["key"] for s in job_snap.mandatory_skills if s.get("key")]
    overlap_set = set(best["matched_skills"]) | cand.skill_keys
    has_zero_mandatory_overlap = bool(mandatory_skills) and not any(
        sk in overlap_set for sk in mandatory_skills
    )
    if (
        not best["has_meaningful_evidence"]
        or has_zero_mandatory_overlap
        or best["fit_score"] < MIN_SUITABLE_FIT_SCORE
    ):
        reason_detail = (
            "Explicit mandatory skills have zero overlap with your resume and verified profile."
            if has_zero_mandatory_overlap
            else (
                "No resume in your library provides relevant evidence matching this role's requirements."
                if not best["has_meaningful_evidence"]
                else f"Score fell below the suitability threshold ({MIN_SUITABLE_FIT_SCORE})."
            )
        )
        rec.recommended_resume = None
        rec.status = ResumeRecommendation.STATUS_COMPLETED
        rec.outcome = ResumeRecommendation.OUTCOME_NO_SUITABLE
        rec.fit_score = best["fit_score"]
        rec.recommendation_explanation = (
            f"Best available resume ('{best['title']}') scored {best['fit_score']}/100 and is not suitable for "
            f"'{job.title}': {reason_detail}"
        )
        rec.factor_scores = best["factor_scores"]
        rec.strengths = best["strengths"]
        rec.gaps = best["gaps"] or ["Resume content does not match key role requirements."]
        rec.alternatives = alternatives
        rec.has_unverified_warnings = best["has_unverified_warnings"]
        rec.unverified_warnings = best["unverified_warnings"]
    else:
        explanation_parts = [
            f"Recommended '{best['title']}' ({best['fit_score']}/100) for '{job.title}' at {job.company_name or 'employer'}."
        ]
        if len(scored_candidates) > 1:
            runner_up = scored_candidates[1]
            explanation_parts.append(
                f"Ranked ahead of '{runner_up['title']}' ({runner_up['fit_score']}/100)."
            )
        if best["has_unverified_warnings"]:
            explanation_parts.append(
                "Note: This resume contains unreviewed extraction or unverified profile discrepancies highlighted below."
            )

        rec.recommended_resume = best["resume"]
        rec.status = ResumeRecommendation.STATUS_COMPLETED
        rec.outcome = ResumeRecommendation.OUTCOME_RECOMMENDED
        rec.fit_score = best["fit_score"]
        rec.recommendation_explanation = " ".join(explanation_parts)
        rec.factor_scores = best["factor_scores"]
        rec.strengths = best["strengths"]
        rec.gaps = best["gaps"]
        rec.alternatives = alternatives
        rec.has_unverified_warnings = best["has_unverified_warnings"]
        rec.unverified_warnings = best["unverified_warnings"]

    rec.error_message = ""
    rec.profile_hash = input_state["profile_hash"]
    rec.resumes_hash = input_state["resumes_hash"]
    rec.job_content_hash = input_state["job_content_hash"]
    rec.evaluation_hash = input_state["evaluation_hash"]
    rec.config_hash = input_state["config_hash"]
    rec.input_signature = input_state["input_signature"]
    rec.evaluated_at = timezone.now()
    rec.save()
    return rec


def request_resume_recommendation(*, user, job: CanonicalJob, refresh: bool = False) -> tuple[ResumeRecommendation, bool]:
    """Create or reuse/enqueue a ResumeRecommendation safely under concurrency."""
    input_state = compute_recommendation_input_state(user, job)
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_REC_TASK_SECONDS)

    with transaction.atomic():
        rec, created = ResumeRecommendation.objects.get_or_create(
            user=user,
            canonical_job=job,
            defaults={
                "status": ResumeRecommendation.STATUS_PENDING,
                **input_state,
            },
        )
        if created:
            return rec, True

        rec = ResumeRecommendation.objects.select_for_update().get(pk=rec.pk)
        if rec.status in {ResumeRecommendation.STATUS_PENDING, ResumeRecommendation.STATUS_PROCESSING}:
            if rec.updated_at >= stale_cutoff:
                return rec, False

        is_stale = rec.input_signature != input_state["input_signature"] or rec.status == ResumeRecommendation.STATUS_STALE
        if rec.status == ResumeRecommendation.STATUS_COMPLETED and not is_stale and not refresh:
            return rec, False

        rec.status = ResumeRecommendation.STATUS_PENDING
        rec.error_message = ""
        rec.profile_hash = input_state["profile_hash"]
        rec.resumes_hash = input_state["resumes_hash"]
        rec.job_content_hash = input_state["job_content_hash"]
        rec.evaluation_hash = input_state["evaluation_hash"]
        rec.config_hash = input_state["config_hash"]
        rec.input_signature = input_state["input_signature"]
        rec.save(
            update_fields=[
                "status",
                "error_message",
                "profile_hash",
                "resumes_hash",
                "job_content_hash",
                "evaluation_hash",
                "config_hash",
                "input_signature",
                "updated_at",
            ]
        )
        return rec, True


def safe_request_resume_recommendation(*, user, job: CanonicalJob, refresh: bool = False) -> tuple[ResumeRecommendation, bool]:
    try:
        return request_resume_recommendation(user=user, job=job, refresh=refresh)
    except IntegrityError:
        return request_resume_recommendation(user=user, job=job, refresh=refresh)
