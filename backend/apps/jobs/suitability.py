from decimal import Decimal
import re
from typing import Any

from apps.preferences.models import JobPreference

from .evaluation_evidence import (
    DEGREE_TIER_LABELS,
    CandidateEvidenceSnapshot,
    JobEvidenceSnapshot,
    meaningful_keywords,
    text_contains_skill,
)

SCORING_CONFIG_VERSION = "score-v1"

# Central authoritative suitability weight table (total MUST equal 100).
SUITABILITY_FACTOR_WEIGHTS: dict[str, tuple[int, str]] = {
    "technical_skills": (25, "Technical Skills"),
    "experience": (15, "Experience"),
    "education": (10, "Education"),
    "projects": (15, "Projects & Practical Work"),
    "responsibilities": (10, "Responsibilities"),
    "seniority": (5, "Seniority Alignment"),
    "salary_compatibility": (8, "Salary Compatibility"),
    "employment_type": (4, "Employment Type"),
    "certifications": (3, "Certifications"),
    "industry": (3, "Industry Relevance"),
    "additional_requirements": (2, "Additional Requirements"),
}

SENIORITY_ORDER = {
    "fresher": 1,
    "junior": 2,
    "mid": 3,
    "senior": 4,
    "lead": 5,
    "manager": 5,
}


def _factor_entry(
    key: str,
    *,
    weight: int,
    label: str,
    status: str,
    match_ratio: float | None,
    explanation: str,
    candidate_evidence: list[str] | None = None,
    job_evidence: list[str] | None = None,
    missing_info: list[str] | None = None,
    requires_clarification: bool = False,
    evidence_sources: list[str] | None = None,
) -> dict[str, Any]:
    awarded = round(weight * max(0.0, min(1.0, match_ratio)), 2) if (status != "unknown" and match_ratio is not None) else None
    return {
        "factor": key,
        "label": label,
        "max_weight": weight,
        "status": status,  # matched | partial | unmatched | unknown
        "match_ratio": round(match_ratio, 4) if match_ratio is not None else None,
        "awarded_points": awarded,
        "explanation": explanation,
        "candidate_evidence": candidate_evidence or [],
        "job_evidence": job_evidence or [],
        "missing_info": missing_info or [],
        "requires_clarification": requires_clarification,
        "evidence_sources": evidence_sources or [],
    }


def _ratio_status(ratio: float) -> str:
    if ratio >= 0.85:
        return "matched"
    if ratio >= 0.35:
        return "partial"
    return "unmatched"


def normalize_annual_salary_range(
    salary_min: int | None,
    salary_max: int | None,
    currency: str,
    raw_text: str,
) -> tuple[float | None, float | None, str, bool]:
    """Normalize explicit job salary numbers to annual figures when period is unambiguous."""
    low = float(salary_min) if salary_min is not None else None
    high = float(salary_max) if salary_max is not None else low
    cur = (currency or "").strip().upper()
    txt = (raw_text or "").lower()

    if low is None:
        return None, None, cur, False

    if any(tok in txt for tok in ("/hr", "per hour", "hourly", "/hour")):
        factor = 2080.0
    elif any(tok in txt for tok in ("/mo", "/month", "per month", "monthly", "p.m.")):
        factor = 12.0
    else:
        factor = 1.0

    # Handle shorthand like $120k where JobDescriptionAnalysis provided text without numeric DB fields.
    return round(low * factor, 2), round((high or low) * factor, 2), cur, True


def _extract_salary_from_text_if_missing(job: JobEvidenceSnapshot) -> tuple[float | None, float | None, str]:
    if job.salary_min is not None:
        low, high, cur, ok = normalize_annual_salary_range(job.salary_min, job.salary_max, job.salary_currency, job.salary_text)
        return (low, high, cur) if ok else (None, None, "")
    if not job.salary_text or job.salary_status != "stated":
        return None, None, ""
    from .normalization import parse_salary_info

    parsed = parse_salary_info(job.salary_text)
    if parsed["salary_min"] is None:
        return None, None, ""
    low, high, cur, ok = normalize_annual_salary_range(
        parsed["salary_min"], parsed["salary_max"], parsed["salary_currency"], job.salary_text
    )
    return (low, high, cur) if ok else (None, None, "")


def evaluate_suitability(
    candidate: CandidateEvidenceSnapshot,
    job: JobEvidenceSnapshot,
    pref: JobPreference | None,
    *,
    eligibility_result: dict[str, Any],
    ai_semantic: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate 0-100 explainable suitability across all 11 weighted factors excluding location."""
    weights = SUITABILITY_FACTOR_WEIGHTS
    factors: dict[str, dict[str, Any]] = {}
    cand_corpus_low = candidate.verified_corpus.lower()
    ai_data = ai_semantic or {}

    # 1. Technical skills (25)
    w, lbl = weights["technical_skills"]
    req_items = job.mandatory_skills + job.informational_skills
    pref_items = job.preferred_skills
    all_job_skills = [(item, 1.0) for item in req_items] + [(item, 0.5) for item in pref_items]

    ai_skills = {}
    for item in ai_data.get("skill_equivalences") or []:
        if isinstance(item, dict) and item.get("job_requirement") and item.get("candidate_evidence"):
            key = item["job_requirement"].strip().lower()
            lvl = item.get("match_level")
            ai_skills[key] = (0.9 if lvl == "full" else 0.5 if lvl == "partial" else 0.0, item["candidate_evidence"])

    if not all_job_skills:
        factors["technical_skills"] = _factor_entry(
            "technical_skills",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job listing did not specify measurable technical skills.",
            missing_info=["Technical skills not listed in job description."],
        )
    elif not candidate.has_profile or not (candidate.technical_skills or candidate.experiences or candidate.projects):
        factors["technical_skills"] = _factor_entry(
            "technical_skills",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="No verified candidate technical skills, experience, or project facts exist.",
            job_evidence=[s["name"] for s, _ in all_job_skills[:8]],
            missing_info=["Add verified technical skills or projects to evaluate technical alignment."],
            requires_clarification=True,
        )
    else:
        total_wt = 0.0
        earned_wt = 0.0
        matched_ev: list[str] = []
        missing_sk: list[str] = []
        used_sources = {"candidate_profile"}
        for s_item, sk_wt in all_job_skills:
            total_wt += sk_wt
            skey = s_item["key"]
            sname = s_item["name"]
            if skey in candidate.skill_keys:
                earned_wt += sk_wt * 1.0
                matched_ev.append(sname)
            elif text_contains_skill(cand_corpus_low, skey):
                earned_wt += sk_wt * 0.85
                matched_ev.append(f"{sname} (in verified experience/projects)")
            elif sname.lower() in ai_skills and ai_skills[sname.lower()][0] > 0:
                score_mult, cev = ai_skills[sname.lower()]
                earned_wt += sk_wt * score_mult
                matched_ev.append(f"{sname} <- {cev}")
                used_sources.add("ai_semantic_equivalence")
            else:
                missing_sk.append(sname)

        ratio = min(1.0, earned_wt / total_wt) if total_wt > 0 else 0.0
        notes = []
        if missing_sk:
            notes.append(f"Unverified job skills: {', '.join(missing_sk[:6])}")
        for h in candidate.unverified_skill_hints:
            if any(h.lower() == m.lower() for m in missing_sk):
                notes.append(f"'{h}' appears only in unconfirmed resume intelligence.")
                used_sources.add("resume_intelligence_unverified")

        factors["technical_skills"] = _factor_entry(
            "technical_skills",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=f"Matched {len(matched_ev)} of {len(all_job_skills)} stated job skills ({round(ratio * 100)}% weighted match).",
            candidate_evidence=matched_ev[:10],
            job_evidence=[s["name"] for s, _ in all_job_skills[:10]],
            missing_info=notes,
            requires_clarification=any("unconfirmed" in n for n in notes),
            evidence_sources=sorted(used_sources),
        )

    # 2. Experience (15)
    w, lbl = weights["experience"]
    if job.min_experience_years is None:
        factors["experience"] = _factor_entry(
            "experience",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job description did not state numeric years of experience.",
            missing_info=["Experience requirement not stated in job description."],
        )
    elif not candidate.has_profile or (not candidate.experiences and not candidate.internships):
        factors["experience"] = _factor_entry(
            "experience",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="No verified work or internship history in candidate profile.",
            job_evidence=[job.experience_text or f"{job.min_experience_years:g}+ yrs"],
            missing_info=["Add verified work experience dates to score experience alignment."],
            requires_clarification=True,
        )
    else:
        cand_exp = candidate.work_experience_years
        if job.seniority in {"fresher", "junior", "unknown"} and job.min_experience_years <= 1.5:
            cand_exp += 0.5 * candidate.internship_years
        if candidate.experience_dates_incomplete and cand_exp < job.min_experience_years:
            factors["experience"] = _factor_entry(
                "experience",
                weight=w,
                label=lbl,
                status="unknown",
                match_ratio=None,
                explanation="Some verified work entries are missing start/end dates.",
                candidate_evidence=[f"{candidate.work_experience_years:.1f} dated yrs"],
                job_evidence=[job.experience_text or f"{job.min_experience_years:g} yrs"],
                missing_info=["Complete missing start/end dates on experience records."],
                requires_clarification=True,
                evidence_sources=["candidate_profile"],
            )
        else:
            ratio = 1.0 if (job.min_experience_years <= 0 or cand_exp >= job.min_experience_years) else max(0.0, cand_exp / job.min_experience_years)
            factors["experience"] = _factor_entry(
                "experience",
                weight=w,
                label=lbl,
                status=_ratio_status(ratio),
                match_ratio=ratio,
                explanation=f"Verified experience ({cand_exp:.1f} yrs effective) compared against {job.min_experience_years:g} yrs.",
                candidate_evidence=[f"{candidate.work_experience_years:.1f} yrs work, {candidate.internship_years:.1f} yrs internship"],
                job_evidence=[job.experience_text or f"{job.min_experience_years:g} yrs"],
                evidence_sources=["candidate_profile"],
            )

    # 3. Education (10)
    w, lbl = weights["education"]
    if not job.education_requirements:
        factors["education"] = _factor_entry(
            "education",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job description did not list explicit education requirements.",
            missing_info=["No formal education requirement stated by employer."],
        )
    elif not candidate.educations:
        factors["education"] = _factor_entry(
            "education",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="No verified education records exist in candidate profile.",
            job_evidence=[e["requirement"] for e in job.education_requirements[:4]],
            missing_info=["Add verified education details to evaluate degree alignment."],
            requires_clarification=True,
        )
    else:
        # Take highest tier stated in education requirements
        req_tiers = [e["tier"] for e in job.education_requirements if e["tier"] > 0]
        target_tier = max(req_tiers) if req_tiers else 0
        edu_checks = [c for c in eligibility_result.get("checks", []) if "degree" in c["explanation"].lower() or "education" in c["explanation"].lower() or any(c["requirement"] == e["requirement"] for e in job.education_requirements)]
        if any(c["assessment"] == "met" for c in edu_checks):
            ratio = 1.0
        elif target_tier > 0 and candidate.highest_degree_tier >= target_tier:
            ratio = 0.7  # Degree tier met, field slightly differed or unspecified
        elif target_tier > 0 and candidate.highest_degree_tier == target_tier - 1:
            ratio = 0.45
        elif any(c["assessment"] == "not_met" for c in edu_checks):
            ratio = 0.15
        else:
            ratio = 0.5
        factors["education"] = _factor_entry(
            "education",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=f"Highest verified tier: {DEGREE_TIER_LABELS.get(candidate.highest_degree_tier, 'Provided')}.",
            candidate_evidence=[f"{e['degree']} {e['field_of_study']}".strip() for e in candidate.educations],
            job_evidence=[e["requirement"] for e in job.education_requirements],
            evidence_sources=["candidate_profile"],
        )

    # 4. Projects & practical work (15)
    w, lbl = weights["projects"]
    job_kw = meaningful_keywords(f"{job.title} {' '.join(s['name'] for s, _ in all_job_skills)} {' '.join(r['text'] for r in job.responsibilities)}")
    if not candidate.has_profile or not candidate.projects:
        factors["projects"] = _factor_entry(
            "projects",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="No verified candidate projects are available to compare practical project work.",
            missing_info=["Add verified projects to score practical project relevance."],
            requires_clarification=candidate.has_profile,
        )
    elif not job_kw:
        factors["projects"] = _factor_entry(
            "projects",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job description lacks enough technical or task detail to evaluate project relevance.",
            missing_info=["Insufficient job content for project comparison."],
        )
    else:
        proj_block = ai_data.get("project_relevance") or {}
        rel_projects = proj_block.get("relevant_projects") or []
        best_kw_ratio = 0.0
        proj_ev: list[str] = []
        job_skill_keys = {s["key"] for s, _ in all_job_skills}
        for p in candidate.projects:
            p_text = f"{p['title']} {p['role']} {p['description']} {' '.join(p['tech_stack'])}"
            p_kw = meaningful_keywords(p_text)
            overlap_skills = sum(1 for sk in job_skill_keys if text_contains_skill(p_text.lower(), sk))
            skill_part = min(1.0, overlap_skills / max(1, min(len(job_skill_keys), 4))) if job_skill_keys else 0.0
            kw_part = min(1.0, len(job_kw & p_kw) / max(3, min(len(job_kw), 8)))
            comb = max(skill_part, 0.7 * skill_part + 0.3 * kw_part)
            if comb > best_kw_ratio:
                best_kw_ratio = comb
            if comb >= 0.3:
                proj_ev.append(p["title"])

        ai_proj_lvl = proj_block.get("match_level")
        ai_mult = {"strong": 1.0, "moderate": 0.7, "weak": 0.35}.get(ai_proj_lvl) if rel_projects else None
        if ai_mult is not None:
            ratio = round(0.55 * best_kw_ratio + 0.45 * ai_mult, 4)
            proj_ev.extend([rp["title"] for rp in rel_projects if rp["title"] not in proj_ev])
            sources = ["candidate_profile", "ai_semantic_equivalence"]
        else:
            ratio = best_kw_ratio
            sources = ["candidate_profile"]

        factors["projects"] = _factor_entry(
            "projects",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=proj_block.get("summary") or f"Evaluated {len(candidate.projects)} verified project(s) against job requirements.",
            candidate_evidence=proj_ev[:6] or [p["title"] for p in candidate.projects[:3]],
            job_evidence=[r["text"][:140] for r in job.responsibilities[:3]] or [job.title],
            evidence_sources=sources,
        )

    # 5. Responsibilities (10)
    w, lbl = weights["responsibilities"]
    resp_texts = [r["text"] for r in job.responsibilities] or ([job.raw_description[:1200]] if job.raw_description else [])
    cand_role_text = " ".join([f"{e['role_title']} {e['description']}" for e in candidate.experiences + candidate.internships] + [p["description"] for p in candidate.projects])
    if not resp_texts:
        factors["responsibilities"] = _factor_entry(
            "responsibilities",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job description provides no explicit responsibilities.",
            missing_info=["Job responsibilities missing from listing."],
        )
    elif not cand_role_text.strip():
        factors["responsibilities"] = _factor_entry(
            "responsibilities",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Candidate profile lacks verified work, internship, or project descriptions.",
            missing_info=["Add experience or project descriptions to evaluate responsibility alignment."],
            requires_clarification=True,
        )
    else:
        r_kw = meaningful_keywords(" ".join(resp_texts))
        c_kw = meaningful_keywords(cand_role_text)
        det_ratio = min(1.0, len(r_kw & c_kw) / max(3, min(len(r_kw), 12))) if r_kw else 0.0
        ai_resp = ai_data.get("responsibility_alignment") or {}
        matched_items = ai_resp.get("matched_items") or []
        ai_mult = {"strong": 1.0, "moderate": 0.7, "weak": 0.35}.get(ai_resp.get("match_level")) if matched_items else None
        if ai_mult is not None:
            ratio = round(0.4 * det_ratio + 0.6 * ai_mult, 4)
            cand_ev = [m["candidate_evidence"] for m in matched_items[:5]]
            job_ev = [m.get("job_evidence") or m["responsibility"] for m in matched_items[:5]]
            sources = ["candidate_profile", "ai_semantic_equivalence"]
        else:
            ratio = det_ratio
            cand_ev = sorted(r_kw & c_kw)[:8]
            job_ev = resp_texts[:3]
            sources = ["candidate_profile"]

        factors["responsibilities"] = _factor_entry(
            "responsibilities",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=ai_resp.get("summary") or "Compared job responsibilities against verified work and project descriptions.",
            candidate_evidence=cand_ev,
            job_evidence=job_ev,
            missing_info=list(ai_resp.get("gap_items") or [])[:5],
            evidence_sources=sources,
        )

    # 6. Seniority alignment (5)
    w, lbl = weights["seniority"]
    job_sen = SENIORITY_ORDER.get(job.seniority)
    cand_sen = None
    if candidate.experiences:
        yrs = candidate.work_experience_years
        cand_sen = 1 if yrs < 1 else 2 if yrs < 3 else 3 if yrs < 6 else 4 if yrs < 10 else 5
    elif pref and pref.experience_level in SENIORITY_ORDER:
        cand_sen = SENIORITY_ORDER[pref.experience_level]

    if job_sen is None or cand_sen is None:
        factors["seniority"] = _factor_entry(
            "seniority",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job seniority or candidate experience tier is not established.",
            missing_info=["Seniority level unavailable for direct comparison."],
        )
    else:
        diff = abs(job_sen - cand_sen)
        ratio = 1.0 if diff == 0 else 0.6 if diff == 1 else 0.25 if diff == 2 else 0.0
        factors["seniority"] = _factor_entry(
            "seniority",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=f"Job seniority '{job.seniority}' vs candidate experience tier ({cand_sen}/5).",
            candidate_evidence=[f"{candidate.work_experience_years:.1f} yrs verified work"],
            job_evidence=[f"Seniority: {job.seniority}"],
            evidence_sources=["candidate_profile", "job_preferences"],
        )

    # 7. Salary compatibility (8)
    w, lbl = weights["salary_compatibility"]
    job_sal_low, job_sal_high, job_cur = _extract_salary_from_text_if_missing(job)
    pref_min = float(pref.salary_min) if (pref and pref.salary_min is not None) else None
    pref_max = float(pref.salary_max) if (pref and pref.salary_max is not None) else None
    pref_cur = (pref.salary_currency or "INR").upper() if pref else ""

    if job_sal_low is None:
        factors["salary_compatibility"] = _factor_entry(
            "salary_compatibility",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job compensation was not disclosed or could not be normalized numerically.",
            missing_info=["Salary range not disclosed by employer."],
        )
    elif pref_min is None and pref_max is None:
        factors["salary_compatibility"] = _factor_entry(
            "salary_compatibility",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Candidate target salary preferences are not configured.",
            job_evidence=[job.salary_text or f"{job_cur} {int(job_sal_low):,}"],
            missing_info=["Configure target salary range in Preferences to evaluate pay fit."],
        )
    elif job_cur and pref_cur and job_cur != pref_cur:
        factors["salary_compatibility"] = _factor_entry(
            "salary_compatibility",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation=f"Job salary currency ({job_cur}) differs from preference currency ({pref_cur}) without live FX conversion.",
            candidate_evidence=[f"Target: {pref_cur} {int(pref_min or 0):,}+"],
            job_evidence=[job.salary_text or f"{job_cur} {int(job_sal_low):,}"],
            missing_info=["Different salary currency requires manual comparison."],
        )
    else:
        target_floor = pref_min or pref_max or 0.0
        offered_top = job_sal_high or job_sal_low
        if offered_top >= target_floor:
            ratio = 1.0
            expl = f"Normalized annual range ({job_cur or pref_cur} {int(job_sal_low):,}–{int(offered_top):,}) meets target minimum."
        elif offered_top > 0 and target_floor > 0:
            ratio = max(0.0, round(offered_top / target_floor, 4))
            expl = f"Normalized annual top ({int(offered_top):,}) is below target floor ({int(target_floor):,})."
        else:
            ratio = 0.0
            expl = "Salary range below target compensation."

        factors["salary_compatibility"] = _factor_entry(
            "salary_compatibility",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=expl,
            candidate_evidence=[f"Target min {pref_cur} {int(target_floor):,}"],
            job_evidence=[job.salary_text or f"{job_cur} {int(job_sal_low):,}-{int(offered_top):,}"],
            evidence_sources=["job_preferences", "job_description"],
        )

    # 8. Employment type (4)
    w, lbl = weights["employment_type"]
    pref_emp = [str(e).strip().lower() for e in (pref.employment_types or []) if str(e).strip()] if pref else []
    if job.employment_type in {"unknown", "other", ""} or not pref_emp:
        factors["employment_type"] = _factor_entry(
            "employment_type",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Employment type in listing or user employment-type preference is unspecified.",
            missing_info=["Employment type comparison unavailable."],
        )
    else:
        matched = job.employment_type in pref_emp
        ratio = 1.0 if matched else 0.0
        factors["employment_type"] = _factor_entry(
            "employment_type",
            weight=w,
            label=lbl,
            status="matched" if matched else "unmatched",
            match_ratio=ratio,
            explanation=f"Job employment type '{job.employment_type}' {'matches' if matched else 'does not match'} preferences.",
            candidate_evidence=pref_emp,
            job_evidence=[job.employment_type],
            evidence_sources=["job_preferences"],
        )

    # 9. Certifications (3)
    w, lbl = weights["certifications"]
    if not job.certifications:
        factors["certifications"] = _factor_entry(
            "certifications",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Job description does not ask for certifications.",
            missing_info=["No certification requirements listed."],
        )
    elif not candidate.certifications:
        factors["certifications"] = _factor_entry(
            "certifications",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Candidate profile has no recorded certifications to evaluate.",
            job_evidence=[c["name"] for c in job.certifications],
            missing_info=["Add certifications if held."],
            requires_clarification=True,
        )
    else:
        hits = 0.0
        matched_c: list[str] = []
        for c in job.certifications:
            ck = " ".join(c["name"].lower().split())
            if any(ck in ac or ac in ck for ac in candidate.active_cert_keys):
                hits += 1.0
                matched_c.append(c["name"])
            elif any(ck in ec or ec in ck for ec in candidate.expired_cert_keys):
                hits += 0.2
        ratio = hits / len(job.certifications)
        factors["certifications"] = _factor_entry(
            "certifications",
            weight=w,
            label=lbl,
            status=_ratio_status(ratio),
            match_ratio=ratio,
            explanation=f"Matched {len(matched_c)} of {len(job.certifications)} mentioned certifications.",
            candidate_evidence=[c["name"] for c in candidate.certifications],
            job_evidence=[c["name"] for c in job.certifications],
            evidence_sources=["candidate_profile"],
        )

    # 10. Industry relevance (3)
    w, lbl = weights["industry"]
    pref_ind = [str(i).strip().lower() for i in (pref.preferred_industries or []) if str(i).strip()] if pref else []
    if not job.industry.strip() or (not pref_ind and not cand_corpus_low):
        factors["industry"] = _factor_entry(
            "industry",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="Industry domain could not be verified across job and candidate data.",
            missing_info=["Domain/industry comparison unavailable."],
        )
    else:
        ind_kw = meaningful_keywords(job.industry)
        matched_pref = any(p in job.industry.lower() or job.industry.lower() in p for p in pref_ind)
        corpus_hit = bool(ind_kw and (ind_kw & meaningful_keywords(candidate.verified_corpus)))
        ratio = 1.0 if matched_pref else 0.7 if corpus_hit else (0.0 if pref_ind else 0.35)
        if not pref_ind and not corpus_hit:
            # No industry preference configured and no explicit domain mention in work history -> neutral unknown rather than unfair deduction
            factors["industry"] = _factor_entry(
                "industry",
                weight=w,
                label=lbl,
                status="unknown",
                match_ratio=None,
                explanation="Candidate industry preferences are not configured and industry is unverified in profile.",
                job_evidence=[job.industry],
                missing_info=["Configure preferred industries if desired."],
            )
        else:
            factors["industry"] = _factor_entry(
                "industry",
                weight=w,
                label=lbl,
                status=_ratio_status(ratio),
                match_ratio=ratio,
                explanation=f"Domain '{job.industry}' evaluated against preferred industries and experience.",
                candidate_evidence=pref_ind or ["Experience corpus"],
                job_evidence=[job.industry],
                evidence_sources=["job_preferences" if pref_ind else "candidate_profile"],
            )

    # 11. Additional requirements (2) — strictly excludes location
    w, lbl = weights["additional_requirements"]
    non_loc_conditions = [
        c
        for c in job.additional_conditions
        if not any(loc_tok in c.get("text", "").lower() for loc_tok in ("relocate", "commute", "located in", "location"))
    ]
    non_tech_names = [s["name"].lower() for s in candidate.non_technical_skills]
    lang_names = [l["name"].lower() for l in candidate.languages]
    if not non_loc_conditions:
        factors["additional_requirements"] = _factor_entry(
            "additional_requirements",
            weight=w,
            label=lbl,
            status="unknown",
            match_ratio=None,
            explanation="No extra non-location requirements specified.",
            missing_info=["No additional conditions to score."],
        )
    else:
        auth_blocked = any(
            re.search(r"\b(authorization|visa|sponsorship|clearance|citizen)\b", c.get("text", ""), re.I)
            for c in non_loc_conditions
        )
        if auth_blocked or not (non_tech_names or lang_names):
            factors["additional_requirements"] = _factor_entry(
                "additional_requirements",
                weight=w,
                label=lbl,
                status="unknown",
                match_ratio=None,
                explanation="Additional conditions require manual user confirmation (e.g. authorization/languages).",
                job_evidence=[c["text"] for c in non_loc_conditions[:3]],
                missing_info=["Confirm additional job conditions manually."],
                requires_clarification=True,
            )
        else:
            cond_kw = meaningful_keywords(" ".join(c["text"] for c in non_loc_conditions))
            cand_add_kw = set(non_tech_names + lang_names)
            hits = sum(1 for k in cand_add_kw if k in " ".join(c["text"].lower() for c in non_loc_conditions))
            ratio = min(1.0, hits / len(non_loc_conditions)) if hits else (0.5 if cond_kw & cand_add_kw else 0.0)
            factors["additional_requirements"] = _factor_entry(
                "additional_requirements",
                weight=w,
                label=lbl,
                status=_ratio_status(ratio),
                match_ratio=ratio,
                explanation="Checked languages and non-technical criteria against stated conditions.",
                candidate_evidence=non_tech_names + lang_names,
                job_evidence=[c["text"] for c in non_loc_conditions[:3]],
                evidence_sources=["candidate_profile"],
            )

    evaluated_weight = sum(f["max_weight"] for f in factors.values() if f["status"] != "unknown")
    unknown_weight = 100 - evaluated_weight
    earned_points = round(sum(float(f["awarded_points"] or 0.0) for f in factors.values() if f["status"] != "unknown"), 2)

    if evaluated_weight > 0:
        normalized_score = round((earned_points / evaluated_weight) * 100.0, 2)
        normalized_score = max(0.0, min(100.0, normalized_score))
    else:
        normalized_score = None

    completeness_pct = round(float(evaluated_weight), 2)
    core_keys = ("technical_skills", "experience", "education", "projects", "responsibilities")
    is_provisional = (
        evaluated_weight < 75
        or eligibility_result.get("eligibility_status") == "unknown"
        or any(factors[k]["status"] == "unknown" for k in core_keys)
    )

    strengths: list[str] = []
    gaps: list[str] = []
    missing_information: list[str] = []
    clarification_needed: list[str] = []

    for f in factors.values():
        if f["status"] == "matched":
            strengths.append(f"{f['label']}: {f['explanation']}")
        elif f["status"] == "partial":
            strengths.append(f"{f['label']} (partial): {f['explanation']}")
            if f["missing_info"]:
                gaps.append(f"{f['label']}: {f['missing_info'][0]}")
        elif f["status"] == "unmatched":
            gaps.append(f"{f['label']}: {f['explanation']}")
        else:
            for item in f["missing_info"]:
                missing_information.append(f"{f['label']}: {item}")
        if f["requires_clarification"]:
            clarification_needed.append(f"{f['label']}: {f['explanation']}")

    for chk in eligibility_result.get("checks", []):
        if chk.get("requires_clarification"):
            clarification_needed.append(f"{chk['requirement']}: {chk['explanation']}")

    return {
        "suitability_score": Decimal(f"{normalized_score:.2f}") if normalized_score is not None else None,
        "earned_points": Decimal(f"{earned_points:.2f}"),
        "evaluated_weight": evaluated_weight,
        "unknown_weight": unknown_weight,
        "completeness_pct": Decimal(f"{completeness_pct:.2f}"),
        "is_provisional": is_provisional,
        "factor_assessments": factors,
        "strengths": strengths[:10],
        "gaps": gaps[:10],
        "missing_information": missing_information[:12],
        "clarification_needed": list(dict.fromkeys(clarification_needed))[:12],
    }
