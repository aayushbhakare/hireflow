from typing import Any

from .evaluation_evidence import (
    CS_EQUIVALENT_FIELDS,
    DEGREE_TIER_LABELS,
    CandidateEvidenceSnapshot,
    JobEvidenceSnapshot,
    meaningful_keywords,
    normalize_skill_key,
    text_contains_skill,
)


def _has_conflict(candidate: CandidateEvidenceSnapshot, keywords: tuple[str, ...]) -> str | None:
    for conflict in candidate.conflicts:
        text = f"{conflict.get('field', '')} {conflict.get('detail', '')}".lower()
        if any(k in text for k in keywords):
            return str(conflict.get("detail") or f"Conflicting candidate information for {conflict.get('field')}.")
    return None


def _fields_compatible(req_text: str, cand_field: str) -> bool | None:
    req_low = req_text.lower()
    cand_low = (cand_field or "").strip().lower()
    # Extract common discipline cue words from requirement ("in computer science", "in finance", etc.)
    discipline_cues = [
        "computer science",
        "computer engineering",
        "information technology",
        "software engineering",
        "engineering",
        "mathematics",
        "statistics",
        "data science",
        "finance",
        "accounting",
        "marketing",
        "design",
        "biology",
        "chemistry",
        "physics",
    ]
    mentioned = [d for d in discipline_cues if d in req_low]
    if not mentioned:
        return True
    if not cand_low:
        return None
    if any(m in cand_low for m in mentioned):
        return True
    if any(m in CS_EQUIVALENT_FIELDS for m in mentioned) and any(cs in cand_low for cs in CS_EQUIVALENT_FIELDS):
        return True
    if "engineering" in mentioned and ("engineering" in cand_low or "technology" in cand_low or "b.tech" in cand_low or "b.e" in cand_low):
        return True
    return False


def evaluate_eligibility(
    candidate: CandidateEvidenceSnapshot,
    job: JobEvidenceSnapshot,
    *,
    ai_semantic: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate mandatory eligibility independently from suitability and location."""
    checks: list[dict[str, Any]] = []

    if not candidate.has_profile:
        checks.append(
            {
                "requirement": "Verified candidate profile",
                "classification": "mandatory",
                "assessment": "unknown",
                "candidate_evidence": [],
                "job_evidence": [job.title] if job.title else [],
                "explanation": "Candidate profile has not been created yet; mandatory qualifications cannot be verified.",
                "requires_clarification": True,
                "evidence_source": "candidate_profile",
            }
        )
        return {
            "eligibility_status": "unknown",
            "checks": checks,
            "summary": "Eligibility is unknown because verified candidate profile data is missing.",
        }

    if job.description_status != "available" and not (
        job.education_requirements or job.mandatory_skills or job.min_experience_years or job.certifications
    ):
        checks.append(
            {
                "requirement": "Job description requirements",
                "classification": "mandatory",
                "assessment": "unknown",
                "candidate_evidence": [],
                "job_evidence": [],
                "explanation": "Job description text was unavailable from the source listing.",
                "requires_clarification": True,
                "evidence_source": "job_description",
            }
        )
        return {
            "eligibility_status": "unknown",
            "checks": checks,
            "summary": "Eligibility is unknown because the job description is missing.",
        }

    cand_text_corpus = candidate.verified_corpus.lower()

    # 1. Education requirements
    for edu_req in job.education_requirements:
        cls = edu_req["classification"]
        if cls not in {"mandatory", "preferred"}:
            cls = "unknown"
        req_text = edu_req["requirement"]
        req_tier = edu_req["tier"]
        job_ev = [edu_req["evidence"]] if edu_req.get("evidence") else [req_text]

        conflict_msg = _has_conflict(candidate, ("education", "degree"))
        if conflict_msg and cls == "mandatory":
            checks.append(
                {
                    "requirement": req_text,
                    "classification": cls,
                    "assessment": "unknown",
                    "candidate_evidence": [f"{e['degree']} {e['field_of_study']}".strip() for e in candidate.educations],
                    "job_evidence": job_ev,
                    "explanation": conflict_msg,
                    "requires_clarification": True,
                    "evidence_source": "profile_vs_resume_conflict",
                }
            )
            continue

        if not candidate.educations:
            checks.append(
                {
                    "requirement": req_text,
                    "classification": cls,
                    "assessment": "unknown",
                    "candidate_evidence": [],
                    "job_evidence": job_ev,
                    "explanation": "No verified education records exist in candidate profile.",
                    "requires_clarification": cls == "mandatory",
                    "evidence_source": "candidate_profile",
                }
            )
            continue

        cand_edu_strs = [f"{e['degree']} ({e['field_of_study']})" if e["field_of_study"] else e["degree"] for e in candidate.educations]
        if req_tier > 0 and candidate.highest_degree_tier > 0:
            if candidate.highest_degree_tier < req_tier:
                checks.append(
                    {
                        "requirement": req_text,
                        "classification": cls,
                        "assessment": "not_met",
                        "candidate_evidence": cand_edu_strs,
                        "job_evidence": job_ev,
                        "explanation": f"Verified education ({DEGREE_TIER_LABELS.get(candidate.highest_degree_tier, 'lower tier')}) is below required {DEGREE_TIER_LABELS.get(req_tier, 'degree level')}.",
                        "requires_clarification": False,
                        "evidence_source": "candidate_profile",
                    }
                )
            else:
                qualifying = [e for e in candidate.educations if e["tier"] >= req_tier]
                compat_vals = [_fields_compatible(req_text, f"{e['degree']} {e['field_of_study']}") for e in qualifying]
                if any(v is True for v in compat_vals):
                    checks.append(
                        {
                            "requirement": req_text,
                            "classification": cls,
                            "assessment": "met",
                            "candidate_evidence": cand_edu_strs,
                            "job_evidence": job_ev,
                            "explanation": "Verified degree level and field align with requirement.",
                            "requires_clarification": False,
                            "evidence_source": "candidate_profile",
                        }
                    )
                elif any(v is None for v in compat_vals):
                    checks.append(
                        {
                            "requirement": req_text,
                            "classification": cls,
                            "assessment": "unknown",
                            "candidate_evidence": cand_edu_strs,
                            "job_evidence": job_ev,
                            "explanation": "Degree tier is satisfied, but field of study is unspecified in profile.",
                            "requires_clarification": cls == "mandatory",
                            "evidence_source": "candidate_profile",
                        }
                    )
                else:
                    checks.append(
                        {
                            "requirement": req_text,
                            "classification": cls,
                            "assessment": "not_met",
                            "candidate_evidence": cand_edu_strs,
                            "job_evidence": job_ev,
                            "explanation": "Verified degree discipline does not match explicitly stated field requirement.",
                            "requires_clarification": False,
                            "evidence_source": "candidate_profile",
                        }
                    )
        else:
            req_kw = meaningful_keywords(req_text)
            cand_kw = meaningful_keywords(" ".join(cand_edu_strs))
            if req_kw and req_kw & cand_kw:
                assessment = "met"
                clarify = False
                expl = "Verified education record matches requirement wording."
            else:
                assessment = "unknown"
                clarify = cls == "mandatory"
                expl = "Cannot deterministically verify degree equivalence from profile education title."
            checks.append(
                {
                    "requirement": req_text,
                    "classification": cls,
                    "assessment": assessment,
                    "candidate_evidence": cand_edu_strs,
                    "job_evidence": job_ev,
                    "explanation": expl,
                    "requires_clarification": clarify,
                    "evidence_source": "candidate_profile",
                }
            )

    # 2. Minimum experience requirement
    if job.min_experience_years is not None and job.min_experience_years > 0:
        cls = "mandatory" if job.experience_classification == "mandatory" else ("preferred" if job.experience_classification == "preferred" else "unknown")
        req_desc = job.experience_text or f"Minimum {job.min_experience_years:g} years experience"
        job_ev = [job.experience_text] if job.experience_text else [req_desc]

        conflict_msg = _has_conflict(candidate, ("experience", "years", "duration"))
        if conflict_msg and cls == "mandatory":
            checks.append(
                {
                    "requirement": req_desc,
                    "classification": cls,
                    "assessment": "unknown",
                    "candidate_evidence": [f"{candidate.work_experience_years} yrs work"],
                    "job_evidence": job_ev,
                    "explanation": conflict_msg,
                    "requires_clarification": True,
                    "evidence_source": "profile_vs_resume_conflict",
                }
            )
        elif not candidate.experiences and not candidate.internships:
            checks.append(
                {
                    "requirement": req_desc,
                    "classification": cls,
                    "assessment": "unknown",
                    "candidate_evidence": [],
                    "job_evidence": job_ev,
                    "explanation": "No verified work experience or internship history provided in profile.",
                    "requires_clarification": cls == "mandatory",
                    "evidence_source": "candidate_profile",
                }
            )
        else:
            effective_years = candidate.work_experience_years
            if job.seniority in {"fresher", "junior", "unknown"} and job.min_experience_years <= 1.0:
                effective_years += candidate.internship_years
            cand_ev = [f"{candidate.work_experience_years:.1f} yrs verified work"]
            if candidate.internship_years > 0:
                cand_ev.append(f"{candidate.internship_years:.1f} yrs verified internship")

            if effective_years >= job.min_experience_years:
                checks.append(
                    {
                        "requirement": req_desc,
                        "classification": cls,
                        "assessment": "met",
                        "candidate_evidence": cand_ev,
                        "job_evidence": job_ev,
                        "explanation": f"Verified experience ({effective_years:.1f} yrs) meets required {job.min_experience_years:g} yrs.",
                        "requires_clarification": False,
                        "evidence_source": "candidate_profile",
                    }
                )
            elif candidate.experience_dates_incomplete or (not candidate.experiences and candidate.internships):
                checks.append(
                    {
                        "requirement": req_desc,
                        "classification": cls,
                        "assessment": "unknown",
                        "candidate_evidence": cand_ev,
                        "job_evidence": job_ev,
                        "explanation": "Work dates are missing or only internship dates are verified; cannot confirm whether minimum experience is met.",
                        "requires_clarification": True,
                        "evidence_source": "candidate_profile",
                    }
                )
            else:
                checks.append(
                    {
                        "requirement": req_desc,
                        "classification": cls,
                        "assessment": "not_met",
                        "candidate_evidence": cand_ev,
                        "job_evidence": job_ev,
                        "explanation": f"Verified work experience ({effective_years:.1f} yrs) is below required {job.min_experience_years:g} yrs.",
                        "requires_clarification": False,
                        "evidence_source": "candidate_profile",
                    }
                )

    # 3. Compulsory technical skills (only explicit mandatory skills fail eligibility)
    ai_equiv_map = {
        normalize_skill_key(item.get("job_requirement", "")): item
        for item in ((ai_semantic or {}).get("skill_equivalences") or [])
        if isinstance(item, dict) and item.get("match_level") == "full" and item.get("candidate_evidence")
    }
    unverified_hint_keys = {normalize_skill_key(h) for h in candidate.unverified_skill_hints}
    has_any_skill_context = bool(
        candidate.technical_skills or candidate.non_technical_skills or candidate.experiences or candidate.projects
    )

    for skill_req in job.mandatory_skills:
        skey = skill_req["key"]
        sname = skill_req["name"]
        job_ev = [skill_req["evidence"]]
        if not has_any_skill_context:
            checks.append(
                {
                    "requirement": f"Compulsory skill: {sname}",
                    "classification": "mandatory",
                    "assessment": "unknown",
                    "candidate_evidence": [],
                    "job_evidence": job_ev,
                    "explanation": "Candidate profile contains no verified skills, work history, or projects yet.",
                    "requires_clarification": True,
                    "evidence_source": "candidate_profile",
                }
            )
            continue

        if skey in candidate.skill_keys or text_contains_skill(cand_text_corpus, skey):
            checks.append(
                {
                    "requirement": f"Compulsory skill: {sname}",
                    "classification": "mandatory",
                    "assessment": "met",
                    "candidate_evidence": [sname],
                    "job_evidence": job_ev,
                    "explanation": f"Verified skill '{sname}' confirmed in candidate profile.",
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile",
                }
            )
        elif skey in ai_equiv_map:
            checks.append(
                {
                    "requirement": f"Compulsory skill: {sname}",
                    "classification": "mandatory",
                    "assessment": "met",
                    "candidate_evidence": [ai_equiv_map[skey]["candidate_evidence"]],
                    "job_evidence": job_ev,
                    "explanation": f"AI-verified skill equivalence grounded in candidate evidence: {ai_equiv_map[skey].get('reasoning', '')}".strip(),
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile_ai_equivalence",
                }
            )
        elif skey in unverified_hint_keys:
            checks.append(
                {
                    "requirement": f"Compulsory skill: {sname}",
                    "classification": "mandatory",
                    "assessment": "unknown",
                    "candidate_evidence": [f"Unconfirmed resume finding: {sname}"],
                    "job_evidence": job_ev,
                    "explanation": f"'{sname}' appeared only in unconfirmed resume intelligence; confirm in Candidate Profile to verify eligibility.",
                    "requires_clarification": True,
                    "evidence_source": "resume_intelligence_unverified",
                }
            )
        else:
            checks.append(
                {
                    "requirement": f"Compulsory skill: {sname}",
                    "classification": "mandatory",
                    "assessment": "not_met",
                    "candidate_evidence": [s["name"] for s in candidate.technical_skills[:8]],
                    "job_evidence": job_ev,
                    "explanation": f"Compulsory skill '{sname}' was not found in verified candidate profile records.",
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile",
                }
            )

    # 4. Certifications
    for cert in job.certifications:
        cls = cert["classification"] if cert["classification"] in {"mandatory", "preferred"} else "unknown"
        cname = cert["name"]
        ckey = " ".join(cname.lower().split())
        job_ev = [cert["evidence"]] if cert.get("evidence") else [cname]

        if any(ckey in ac or ac in ckey for ac in candidate.active_cert_keys):
            checks.append(
                {
                    "requirement": f"Certification: {cname}",
                    "classification": cls,
                    "assessment": "met",
                    "candidate_evidence": [c["name"] for c in candidate.certifications if not c["expired"]],
                    "job_evidence": job_ev,
                    "explanation": "Active verified certification matches requirement.",
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile",
                }
            )
        elif any(ckey in ec or ec in ckey for ec in candidate.expired_cert_keys):
            checks.append(
                {
                    "requirement": f"Certification: {cname}",
                    "classification": cls,
                    "assessment": "not_met",
                    "candidate_evidence": [c["name"] for c in candidate.certifications if c["expired"]],
                    "job_evidence": job_ev,
                    "explanation": "Matching certification in profile is expired.",
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile",
                }
            )
        elif not candidate.certifications:
            checks.append(
                {
                    "requirement": f"Certification: {cname}",
                    "classification": cls,
                    "assessment": "unknown",
                    "candidate_evidence": [],
                    "job_evidence": job_ev,
                    "explanation": "No certifications recorded in candidate profile; confirmation needed if held.",
                    "requires_clarification": cls == "mandatory",
                    "evidence_source": "candidate_profile",
                }
            )
        else:
            checks.append(
                {
                    "requirement": f"Certification: {cname}",
                    "classification": cls,
                    "assessment": "not_met",
                    "candidate_evidence": [c["name"] for c in candidate.certifications],
                    "job_evidence": job_ev,
                    "explanation": f"Required certification '{cname}' not present in verified certifications.",
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile",
                }
            )

    # 5. Explicit application conditions (work authorization, clearance, legal terms — location never checked here)
    for cond in job.additional_conditions + job.required_qualifications:
        cls = "mandatory" if cond.get("classification") == "mandatory" else "unknown"
        text = cond.get("text", "")
        if not text:
            continue
        low = text.lower()
        # Skip duplicates already checked as degree/experience/skills/location or generic soft wording
        if any(
            skip in low
            for skip in (
                "degree",
                "bachelor",
                "master",
                "phd",
                "relocate",
                "commute",
                "located in",
                "communication",
                "problem solving",
                "team player",
            )
        ):
            continue
        if any(str(e["requirement"]).lower() in low or low in str(e["requirement"]).lower() for e in job.education_requirements):
            continue
        if any(text_contains_skill(low, sk["key"]) for sk in job.mandatory_skills + job.informational_skills):
            continue
        if any(ck["name"].lower() in low for ck in job.certifications):
            continue
        if cls != "mandatory":
            checks.append(
                {
                    "requirement": text,
                    "classification": "unknown",
                    "assessment": "unknown",
                    "candidate_evidence": [],
                    "job_evidence": [cond.get("evidence") or text],
                    "explanation": "Condition classification is ambiguous in job description.",
                    "requires_clarification": False,
                    "evidence_source": "job_description",
                }
            )
            continue

        # Explicit contradiction check against verified summary; otherwise honest unknown (e.g. work authorization)
        summary_low = (candidate.summary or "").lower()
        if ("no visa sponsorship" in low or "without sponsorship" in low) and "requires visa sponsorship" in summary_low:
            checks.append(
                {
                    "requirement": text,
                    "classification": "mandatory",
                    "assessment": "not_met",
                    "candidate_evidence": [candidate.summary[:200]],
                    "job_evidence": [cond.get("evidence") or text],
                    "explanation": "Candidate profile summary states sponsorship is required while role explicitly disallows sponsorship.",
                    "requires_clarification": False,
                    "evidence_source": "candidate_profile",
                }
            )
        else:
            checks.append(
                {
                    "requirement": text,
                    "classification": "mandatory",
                    "assessment": "unknown",
                    "candidate_evidence": [],
                    "job_evidence": [cond.get("evidence") or text],
                    "explanation": "Explicit mandatory condition (such as work authorization or clearance) cannot be verified automatically from profile fields.",
                    "requires_clarification": True,
                    "evidence_source": "candidate_profile",
                }
            )

    mandatory_checks = [c for c in checks if c["classification"] == "mandatory"]
    failed_mandatory = [c for c in mandatory_checks if c["assessment"] == "not_met"]
    unknown_mandatory = [c for c in mandatory_checks if c["assessment"] == "unknown"]

    if failed_mandatory:
        overall = "ineligible"
        summary = f"Ineligible: {len(failed_mandatory)} mandatory requirement(s) not met ({failed_mandatory[0]['requirement']})."
    elif unknown_mandatory:
        overall = "unknown"
        summary = f"Eligibility unknown: {len(unknown_mandatory)} mandatory requirement(s) require confirmation ({unknown_mandatory[0]['requirement']})."
    elif not checks and not (candidate.technical_skills or candidate.experiences or candidate.educations or candidate.projects):
        overall = "unknown"
        summary = "Eligibility unknown: verified candidate profile sections are empty."
    else:
        overall = "eligible"
        summary = (
            f"Eligible: all {len(mandatory_checks)} mandatory requirement(s) satisfied."
            if mandatory_checks
            else "Eligible: no unmet or unverified mandatory blockers detected."
        )

    return {
        "eligibility_status": overall,
        "checks": checks,
        "summary": summary,
    }
