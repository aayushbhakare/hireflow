from decimal import Decimal
import re
from typing import Any

from apps.preferences.models import JobPreference

from .evaluation_evidence import CandidateEvidenceSnapshot, JobEvidenceSnapshot

PRIORITY_CONFIG_VERSION = "prio-v1"

# Configurable priority parameters; intentionally independent of location and separate from suitability arithmetic.
PRIORITY_CONFIG: dict[str, Any] = {
    "weights": {
        "suitability_fit": 40.0,
        "completeness_confidence": 15.0,
        "role_preference_match": 25.0,
        "salary_readiness": 10.0,
        "employment_type_match": 5.0,
        "application_readiness": 5.0,
    },
    "thresholds": {
        "high_min_score": 75.0,
        "high_min_completeness": 65.0,
        "medium_min_score": 50.0,
    },
}


def compute_application_priority(
    *,
    eligibility_result: dict[str, Any],
    suitability_result: dict[str, Any],
    candidate: CandidateEvidenceSnapshot,
    job: JobEvidenceSnapshot,
    pref: JobPreference | None,
) -> dict[str, Any]:
    """Compute actionable application priority separately from suitability, excluding location."""
    elig_status = eligibility_result.get("eligibility_status", "unknown")
    suit_score_dec = suitability_result.get("suitability_score")
    suit_score = float(suit_score_dec) if suit_score_dec is not None else 0.0
    completeness_pct = float(suitability_result.get("completeness_pct") or 0.0)
    is_provisional = bool(suitability_result.get("is_provisional"))
    factors = suitability_result.get("factor_assessments") or {}

    if elig_status == "ineligible":
        return {
            "priority_category": "not_actionable",
            "priority_score": Decimal("0.00"),
            "priority_reasoning": {
                "actionable": False,
                "blockers": [eligibility_result.get("summary") or "Mandatory eligibility requirement not met."],
                "components": {},
                "explanation": "Not actionable: ineligible candidates never receive an actionable priority regardless of suitability score.",
            },
        }

    if elig_status != "eligible":
        return {
            "priority_category": "not_actionable",
            "priority_score": Decimal("0.00"),
            "priority_reasoning": {
                "actionable": False,
                "blockers": [eligibility_result.get("summary") or "Mandatory eligibility could not be confirmed."],
                "components": {
                    "suitability_reference": suit_score,
                    "completeness_pct": completeness_pct,
                },
                "explanation": "Not actionable yet: mandatory eligibility is unknown and requires clarification before prioritization.",
            },
        }

    w = PRIORITY_CONFIG["weights"]
    t = PRIORITY_CONFIG["thresholds"]

    # 1. Base normalized suitability scaled cleanly (0..50)
    fit_pts = round((suit_score / 100.0) * w["suitability_fit"], 2)

    # 2. Evidence completeness & verification confidence (0..15)
    conf_pts = round((completeness_pct / 100.0) * w["completeness_confidence"], 2)

    # 3. Target role alignment from JobPreference (0..15) — unknown target_roles treated neutrally (50%)
    target_roles = [str(r).strip().lower() for r in (pref.target_roles or []) if str(r).strip()] if pref else []
    title_low = (job.title or "").lower()
    if not target_roles:
        role_pts = round(0.5 * w["role_preference_match"], 2)
        role_note = "No target roles configured (neutral)."
    else:
        title_tokens = set(re.findall(r"[a-z0-9+#]+", title_low))
        best_role_match = 0.0
        for role in target_roles:
            if role in title_low:
                best_role_match = 1.0
                break
            r_tokens = set(re.findall(r"[a-z0-9+#]+", role))
            if r_tokens and (r_tokens & title_tokens):
                overlap = len(r_tokens & title_tokens) / len(r_tokens)
                best_role_match = max(best_role_match, overlap)
        role_pts = round(best_role_match * w["role_preference_match"], 2)
        role_note = f"Title alignment with target roles: {round(best_role_match * 100)}%."

    # 4. Salary readiness (0..10) — unknown salary treated neutrally (50%), known mismatch gets 0
    sal_factor = factors.get("salary_compatibility") or {}
    if sal_factor.get("status") == "unknown":
        sal_pts = round(0.5 * w["salary_readiness"], 2)
    else:
        sal_pts = round(float(sal_factor.get("match_ratio") or 0.0) * w["salary_readiness"], 2)

    # 5. Employment type match (0..5) — unknown treated neutrally (50%)
    emp_factor = factors.get("employment_type") or {}
    if emp_factor.get("status") == "unknown":
        emp_pts = round(0.5 * w["employment_type_match"], 2)
    else:
        emp_pts = round(float(emp_factor.get("match_ratio") or 0.0) * w["employment_type_match"], 2)

    # 6. Application readiness (0..5): destination URL available + zero pending clarifications + profile exists
    ready_ratio = 0.0
    if candidate.has_profile:
        ready_ratio += 0.4
    if job.job.application_url:
        ready_ratio += 0.4
    if not suitability_result.get("clarification_needed"):
        ready_ratio += 0.2
    ready_pts = round(ready_ratio * w["application_readiness"], 2)

    total = round(min(100.0, fit_pts + conf_pts + role_pts + sal_pts + emp_pts + ready_pts), 2)

    if total >= t["high_min_score"] and completeness_pct >= t["high_min_completeness"] and not is_provisional:
        category = "high"
    elif total >= t["medium_min_score"]:
        category = "medium"
    else:
        category = "low"

    return {
        "priority_category": category,
        "priority_score": Decimal(f"{total:.2f}"),
        "priority_reasoning": {
            "actionable": True,
            "blockers": [],
            "components": {
                "suitability_fit": fit_pts,
                "completeness_confidence": conf_pts,
                "role_preference_match": role_pts,
                "salary_readiness": sal_pts,
                "employment_type_match": emp_pts,
                "application_readiness": ready_pts,
            },
            "notes": [
                role_note,
                f"Completeness {completeness_pct:.0f}% ({'provisional' if is_provisional else 'verified'}).",
            ],
            "explanation": (
                f"Eligible job ranked '{category}' priority ({total:.1f}/100) combining verified suitability "
                f"({suit_score:.1f}), completeness ({completeness_pct:.0f}%), role alignment, and preference fit."
            ),
        },
    }
