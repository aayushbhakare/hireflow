from datetime import timedelta
import hashlib
import json
import logging
from typing import Any

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models.signals import post_delete, post_save
from django.utils import timezone

from apps.ai.service import AIService
from apps.ai.types import AIServiceError, safe_ai_error_message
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
from apps.resumes.models import ResumeIntelligence

from .eligibility import evaluate_eligibility
from .evaluation_evidence import (
    build_candidate_evidence_snapshot,
    build_job_evidence_snapshot,
    compute_job_content_hash,
    compute_preferences_hash,
    compute_resume_context_hash,
)
from .evaluation_validators import (
    EVALUATION_PROMPT_NAME,
    EVALUATION_PROMPT_VERSION,
    build_anonymized_ai_inputs,
    scrub_semantic_ai_response,
)
from .models import CanonicalJob, JobDescriptionAnalysis, JobEvaluation
from .priority import PRIORITY_CONFIG, PRIORITY_CONFIG_VERSION, compute_application_priority
from .suitability import SCORING_CONFIG_VERSION, SUITABILITY_FACTOR_WEIGHTS, evaluate_suitability

logger = logging.getLogger(__name__)

User = get_user_model()
EVALUATION_VERSION = "eval-v1"
STALE_EVAL_TASK_SECONDS = 120
MIN_SEMANTIC_AI_DESC_CHARS = 40


def compute_scoring_config_hash() -> str:
    payload = {
        "evaluation_version": EVALUATION_VERSION,
        "scoring_config_version": SCORING_CONFIG_VERSION,
        "suitability_weights": SUITABILITY_FACTOR_WEIGHTS,
        "priority_config_version": PRIORITY_CONFIG_VERSION,
        "priority_config": PRIORITY_CONFIG,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_user_evaluation_base_state(user) -> dict[str, str]:
    cand_snap = build_candidate_evidence_snapshot(user)
    pref = JobPreference.objects.filter(user=user).first()
    return {
        "profile_hash": cand_snap.profile_hash,
        "preferences_hash": compute_preferences_hash(pref),
        "resume_context_hash": cand_snap.resume_context_hash or compute_resume_context_hash(user),
        "evaluation_version": EVALUATION_VERSION,
        "scoring_config_version": SCORING_CONFIG_VERSION,
        "scoring_config_hash": compute_scoring_config_hash(),
    }


def compute_evaluation_input_state(
    user,
    job: CanonicalJob,
    *,
    base_state: dict[str, str] | None = None,
) -> dict[str, str]:
    base = base_state or compute_user_evaluation_base_state(user)
    job_hash = compute_job_content_hash(job)

    sig_payload = "|".join(
        [
            base["profile_hash"],
            base["preferences_hash"],
            job_hash,
            base["resume_context_hash"],
            base["evaluation_version"],
            base["scoring_config_version"],
            base["scoring_config_hash"],
        ]
    )
    signature = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()
    return {
        **base,
        "job_content_hash": job_hash,
        "input_signature": signature,
    }


def get_stale_reasons(evaluation: JobEvaluation, current_state: dict[str, str] | None = None) -> list[str]:
    if evaluation.status not in {JobEvaluation.STATUS_COMPLETED, JobEvaluation.STATUS_STALE}:
        return []
    state = current_state or compute_evaluation_input_state(evaluation.user, evaluation.canonical_job)
    reasons: list[str] = []
    if evaluation.profile_hash != state["profile_hash"]:
        reasons.append("profile_changed")
    if evaluation.preferences_hash != state["preferences_hash"]:
        reasons.append("preferences_changed")
    if evaluation.job_content_hash != state["job_content_hash"]:
        reasons.append("job_changed")
    if evaluation.resume_context_hash != state["resume_context_hash"]:
        reasons.append("resume_changed")
    if (
        evaluation.scoring_config_hash != state["scoring_config_hash"]
        or evaluation.evaluation_version != state["evaluation_version"]
        or evaluation.scoring_config_version != state["scoring_config_version"]
    ):
        reasons.append("scoring_config_changed")
    return reasons


def is_evaluation_stale(evaluation: JobEvaluation, current_state: dict[str, str] | None = None) -> bool:
    if evaluation.status == JobEvaluation.STATUS_STALE:
        return True
    return bool(get_stale_reasons(evaluation, current_state))


def request_job_evaluation(
    *,
    user,
    job: CanonicalJob,
    refresh: bool = False,
) -> tuple[JobEvaluation, bool]:
    """Create or reuse a per-user/job JobEvaluation safely without duplicate concurrent work."""
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_EVAL_TASK_SECONDS)
    state = compute_evaluation_input_state(user, job)

    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        existing = (
            JobEvaluation.objects.select_for_update()
            .filter(user=user, canonical_job=job)
            .first()
        )
        if existing is not None:
            is_active = (
                existing.status in {JobEvaluation.STATUS_PENDING, JobEvaluation.STATUS_PROCESSING}
                and existing.updated_at >= stale_cutoff
            )
            if is_active:
                return existing, False

            stale = is_evaluation_stale(existing, state)
            if existing.status == JobEvaluation.STATUS_COMPLETED and not stale and not refresh:
                return existing, False

            existing.status = JobEvaluation.STATUS_PENDING
            existing.error_message = ""
            existing.save(update_fields=["status", "error_message", "updated_at"])
            return existing, True

        try:
            with transaction.atomic():
                evaluation = JobEvaluation.objects.create(
                    user=user,
                    canonical_job=job,
                    status=JobEvaluation.STATUS_PENDING,
                    profile_hash=state["profile_hash"],
                    preferences_hash=state["preferences_hash"],
                    job_content_hash=state["job_content_hash"],
                    resume_context_hash=state["resume_context_hash"],
                    evaluation_version=state["evaluation_version"],
                    scoring_config_version=state["scoring_config_version"],
                    scoring_config_hash=state["scoring_config_hash"],
                    input_signature=state["input_signature"],
                )
            return evaluation, True
        except IntegrityError:
            existing = JobEvaluation.objects.get(user=user, canonical_job=job)
            return existing, False


def _run_optional_semantic_ai(
    user,
    cand_snap,
    job_snap,
    *,
    use_ai: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any], list[dict[str, str]]]:
    meta: dict[str, Any] = {
        "ai_used": False,
        "prompt_version": "",
        "ai_provider": "",
        "ai_model": "",
        "cache_hit": False,
    }
    if not use_ai or not cand_snap.has_profile:
        return None, meta, []
    if len(job_snap.raw_description) < MIN_SEMANTIC_AI_DESC_CHARS:
        return None, meta, []
    if not (cand_snap.technical_skills or cand_snap.experiences or cand_snap.projects):
        return None, meta, []

    ai_service = AIService()
    if not ai_service.get_provider_status().get("any_configured"):
        return None, meta, []

    try:
        response = ai_service.execute(
            prompt_name=EVALUATION_PROMPT_NAME,
            prompt_version=EVALUATION_PROMPT_VERSION,
            inputs=build_anonymized_ai_inputs(cand_snap, job_snap),
            user=user,
        )
    except AIServiceError as exc:
        logger.warning(
            "Semantic AI evaluation fallback to deterministic user_id=%s category=%s",
            user.id,
            exc.category,
        )
        return (
            None,
            meta,
            [
                {
                    "section": "semantic_ai",
                    "item": "AI semantic check",
                    "reason": safe_ai_error_message(exc),
                }
            ],
        )
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.warning("Unexpected AI provider failure during evaluation user_id=%s; falling back cleanly.", user.id)
        return (
            None,
            meta,
            [
                {
                    "section": "semantic_ai",
                    "item": "AI semantic check",
                    "reason": "AI semantic enhancement failed; used deterministic evaluation only.",
                }
            ],
        )

    cleaned, warnings = scrub_semantic_ai_response(response, cand_snap, job_snap)
    meta.update(
        {
            "ai_used": True,
            "prompt_version": response.prompt_version,
            "ai_provider": response.provider,
            "ai_model": response.model_id,
            "cache_hit": response.cache_hit,
        }
    )
    return cleaned, meta, warnings


def run_job_evaluation(evaluation: JobEvaluation, *, use_ai: bool = True) -> JobEvaluation:
    """Execute full deterministic + validated-semantic evaluation and persist results cleanly."""
    job = CanonicalJob.objects.select_related("analysis").get(pk=evaluation.canonical_job_id)
    user = evaluation.user

    cand_snap = build_candidate_evidence_snapshot(user)
    job_snap = build_job_evidence_snapshot(job)
    pref = JobPreference.objects.filter(user=user).first()
    state = compute_evaluation_input_state(user, job)

    ai_semantic, ai_meta, evidence_warnings = _run_optional_semantic_ai(
        user,
        cand_snap,
        job_snap,
        use_ai=use_ai,
    )

    elig = evaluate_eligibility(cand_snap, job_snap, ai_semantic=ai_semantic)
    suit = evaluate_suitability(
        cand_snap,
        job_snap,
        pref,
        eligibility_result=elig,
        ai_semantic=ai_semantic,
    )
    prio = compute_application_priority(
        eligibility_result=elig,
        suitability_result=suit,
        candidate=cand_snap,
        job=job_snap,
        pref=pref,
    )

    now = timezone.now()
    evaluation.status = JobEvaluation.STATUS_COMPLETED
    evaluation.error_message = ""
    evaluation.profile_hash = state["profile_hash"]
    evaluation.preferences_hash = state["preferences_hash"]
    evaluation.job_content_hash = state["job_content_hash"]
    evaluation.resume_context_hash = state["resume_context_hash"]
    evaluation.evaluation_version = state["evaluation_version"]
    evaluation.scoring_config_version = state["scoring_config_version"]
    evaluation.scoring_config_hash = state["scoring_config_hash"]
    evaluation.input_signature = state["input_signature"]

    evaluation.eligibility_status = elig["eligibility_status"]
    evaluation.eligibility_checks = elig["checks"]
    evaluation.eligibility_summary = elig["summary"]

    evaluation.suitability_score = suit["suitability_score"]
    evaluation.earned_points = suit["earned_points"]
    evaluation.evaluated_weight = suit["evaluated_weight"]
    evaluation.unknown_weight = suit["unknown_weight"]
    evaluation.completeness_pct = suit["completeness_pct"]
    evaluation.is_provisional = suit["is_provisional"]
    evaluation.factor_assessments = suit["factor_assessments"]
    evaluation.strengths = suit["strengths"]
    evaluation.gaps = suit["gaps"]
    evaluation.missing_information = suit["missing_information"]
    evaluation.clarification_needed = suit["clarification_needed"]

    evaluation.priority_category = prio["priority_category"]
    evaluation.priority_score = prio["priority_score"]
    evaluation.priority_reasoning = prio["priority_reasoning"]

    evaluation.ai_used = ai_meta["ai_used"]
    evaluation.prompt_version = ai_meta["prompt_version"]
    evaluation.ai_provider = ai_meta["ai_provider"]
    evaluation.ai_model = ai_meta["ai_model"]
    evaluation.cache_hit = ai_meta["cache_hit"]
    evaluation.evidence_warnings = evidence_warnings
    evaluation.evaluated_at = now
    evaluation.save()
    return evaluation


def _mark_stale_for_user_if_hash_changed(user_id: int) -> None:
    evals = JobEvaluation.objects.filter(user_id=user_id, status=JobEvaluation.STATUS_COMPLETED).select_related("user", "canonical_job", "canonical_job__analysis")
    if not evals.exists():
        return
    user_obj = evals[0].user
    cand_hash = build_candidate_evidence_snapshot(user_obj).profile_hash
    pref_hash = compute_preferences_hash(JobPreference.objects.filter(user=user_obj).first())
    resume_hash = compute_resume_context_hash(user_obj)
    stale_ids = [
        ev.id
        for ev in evals
        if ev.profile_hash != cand_hash
        or ev.preferences_hash != pref_hash
        or ev.resume_context_hash != resume_hash
    ]
    if stale_ids:
        JobEvaluation.objects.filter(id__in=stale_ids).update(status=JobEvaluation.STATUS_STALE, updated_at=timezone.now())


def _on_candidate_profile_change(sender, instance, **kwargs):
    user_id = getattr(instance, "user_id", None)
    if user_id is None and hasattr(instance, "profile") and instance.profile is not None:
        user_id = instance.profile.user_id
    if user_id:
        _mark_stale_for_user_if_hash_changed(user_id)


def _on_preference_change(sender, instance, **kwargs):
    if getattr(instance, "user_id", None):
        _mark_stale_for_user_if_hash_changed(instance.user_id)


def _on_resume_intel_change(sender, instance, **kwargs):
    resume = getattr(instance, "resume", None)
    if resume and resume.user_id:
        _mark_stale_for_user_if_hash_changed(resume.user_id)


def _on_job_change(sender, instance, **kwargs):
    evals = JobEvaluation.objects.filter(canonical_job=instance, status=JobEvaluation.STATUS_COMPLETED).select_related("canonical_job__analysis")
    for ev in evals:
        if ev.job_content_hash != compute_job_content_hash(instance):
            JobEvaluation.objects.filter(pk=ev.pk).update(status=JobEvaluation.STATUS_STALE, updated_at=timezone.now())


def _on_analysis_change(sender, instance, **kwargs):
    jobs = CanonicalJob.objects.filter(analysis=instance).select_related("analysis")
    for job in jobs:
        _on_job_change(CanonicalJob, job)


_SIGNALS_REGISTERED = False


def register_evaluation_signals() -> None:
    global _SIGNALS_REGISTERED
    if _SIGNALS_REGISTERED:
        return
    for model in (CandidateProfile, Education, Skill, Experience, Internship, Project, Certification, Language):
        post_save.connect(_on_candidate_profile_change, sender=model, weak=False)
        post_delete.connect(_on_candidate_profile_change, sender=model, weak=False)

    post_save.connect(_on_preference_change, sender=JobPreference, weak=False)
    post_delete.connect(_on_preference_change, sender=JobPreference, weak=False)
    post_save.connect(_on_resume_intel_change, sender=ResumeIntelligence, weak=False)
    post_save.connect(_on_job_change, sender=CanonicalJob, weak=False)
    post_save.connect(_on_analysis_change, sender=JobDescriptionAnalysis, weak=False)
    _SIGNALS_REGISTERED = True
