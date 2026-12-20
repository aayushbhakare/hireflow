from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models.signals import post_delete, post_save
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
from apps.portals.models import PortalConnection, PortalResumeState
from apps.portals.resume_state import compare_portal_resume_with_recommendation
from apps.preferences.models import JobPreference
from apps.resumes.models import Resume, ResumeExtraction, ResumeIntelligence

from .application_answers import build_application_answers
from .application_mapping import build_application_field_mappings
from .evaluation import request_job_evaluation, run_job_evaluation
from .evaluation_evidence import (
    _sha256_json,
    build_candidate_evidence_snapshot,
    build_job_evidence_snapshot,
    compute_job_content_hash,
    compute_preferences_hash,
)
from .models import (
    ApplicationAnswer,
    ApplicationFieldMapping,
    ApplicationPreparation,
    CanonicalJob,
    JobEvaluation,
    ResumeRecommendation,
    TailoredResume,
)
from .resume_recommendation import (
    MIN_SUITABLE_FIT_SCORE,
    compute_resumes_library_hash,
    run_resume_recommendation,
    safe_request_resume_recommendation,
)

STALE_PREP_TASK_SECONDS = 120


def resolve_portal_connection_for_job(user, job: CanonicalJob) -> PortalConnection | None:
    """Resolve matching PortalConnection for job destination or primary source."""
    for key in (job.destination_connector, job.destination_source, job.primary_source):
        clean_key = (key or "").strip().lower()
        if not clean_key:
            continue
        conn = PortalConnection.objects.filter(user=user, portal=clean_key).first()
        if conn is not None:
            return conn
    if job.destination_type in {CanonicalJob.DEST_EMPLOYER_CAREER, CanonicalJob.DEST_EXTERNAL_ATS}:
        return PortalConnection.objects.filter(
            user=user,
            portal="company_portal",
        ).first()
    return None


def compute_portal_state_hash(connection: PortalConnection | None) -> str:
    if connection is None:
        return _sha256_json({"connection": None})
    rstate = getattr(connection, "resume_state", None)
    return _sha256_json(
        {
            "id": str(connection.id),
            "status": connection.status,
            "resume_handling_mode": connection.resume_handling_mode,
            "preferred_resume_id": str(connection.preferred_resume_id) if connection.preferred_resume_id else "",
            "state_status": rstate.status if rstate else "none",
            "matched_resume_id": str(rstate.matched_library_resume_id) if (rstate and rstate.matched_library_resume_id) else "",
            "detected_name": rstate.detected_resume_name if rstate else "",
            "user_confirmed": bool(rstate and rstate.user_confirmed),
        }
    )


def compute_preparation_profile_hash(user) -> str:
    cand = build_candidate_evidence_snapshot(user)
    profile = CandidateProfile.objects.filter(user=user, is_verified=True).first()
    contact_payload = {
        "full_name": profile.full_name if profile else "",
        "phone": profile.phone if profile else "",
        "contact_email": profile.contact_email if profile else "",
        "linkedin_url": profile.linkedin_url if profile else "",
        "github_url": profile.github_url if profile else "",
        "portfolio_url": getattr(profile, "portfolio_url", "") if profile else "",
        "user_email": user.email if getattr(user, "is_email_verified", False) else "",
    }
    return _sha256_json({"evidence_hash": cand.profile_hash, "contact": contact_payload})


def compute_preparation_input_state(user, job: CanonicalJob) -> dict[str, str]:
    profile_hash = compute_preparation_profile_hash(user)
    pref = JobPreference.objects.filter(user=user).first()
    pref_hash = compute_preferences_hash(pref)
    if pref is not None:
        pref_hash = _sha256_json(
            {
                "eval_pref_hash": pref_hash,
                "notice_period_days": pref.notice_period_days,
            }
        )
    resumes_hash = compute_resumes_library_hash(user)
    job_hash = compute_job_content_hash(job)
    latest_eval = JobEvaluation.objects.filter(user=user, canonical_job=job).first()
    eval_hash = _sha256_json(
        {
            "status": latest_eval.status if latest_eval else "none",
            "eligibility": latest_eval.eligibility_status if latest_eval else "unknown",
            "score": float(latest_eval.suitability_score)
            if (latest_eval and latest_eval.suitability_score is not None)
            else None,
            "sig": latest_eval.input_signature if latest_eval else "",
        }
    )
    conn = resolve_portal_connection_for_job(user, job)
    portal_hash = compute_portal_state_hash(conn)

    sig = _sha256_json(
        {
            "profile_hash": profile_hash,
            "preferences_hash": pref_hash,
            "resumes_hash": resumes_hash,
            "job_content_hash": job_hash,
            "evaluation_hash": eval_hash,
            "portal_state_hash": portal_hash,
        }
    )
    return {
        "profile_hash": profile_hash,
        "preferences_hash": pref_hash,
        "resumes_hash": resumes_hash,
        "job_content_hash": job_hash,
        "evaluation_hash": eval_hash,
        "portal_state_hash": portal_hash,
        "input_signature": sig,
    }


def compute_preparation_readiness(preparation: ApplicationPreparation, *, persist: bool = True) -> ApplicationPreparation:
    """Evaluate all 7 Phase 9 readiness rules strictly and update preparation status & checklist."""
    job = preparation.canonical_job
    evaluation = preparation.evaluation
    rec = preparation.resume_recommendation
    selected_resume = preparation.selected_resume
    tailored = preparation.tailored_resume
    portal_conn = preparation.portal_connection or resolve_portal_connection_for_job(preparation.user, job)

    blockers: list[str] = []
    missing_items: list[str] = []
    conflicts: list[str] = []
    required_approvals: list[str] = []
    checklist: list[dict[str, Any]] = []

    # 1. Eligibility check (never ready for ineligible or unknown).
    elig_passed = (
        evaluation is not None
        and evaluation.status == JobEvaluation.STATUS_COMPLETED
        and evaluation.eligibility_status == JobEvaluation.ELIGIBILITY_ELIGIBLE
    )
    if not elig_passed:
        if evaluation is None:
            msg = "Job eligibility has not been evaluated yet."
        elif evaluation.status != JobEvaluation.STATUS_COMPLETED:
            msg = f"Job evaluation status is '{evaluation.status}'."
        else:
            msg = f"Candidate eligibility is '{evaluation.eligibility_status}' (must be 'eligible')."
        blockers.append(msg)
        checklist.append({"key": "eligibility", "label": "Candidate eligible for job", "passed": False, "detail": msg})
    else:
        checklist.append(
            {
                "key": "eligibility",
                "label": "Candidate eligible for job",
                "passed": True,
                "detail": f"Eligibility verified ({evaluation.suitability_score}/100 suitability).",
            }
        )

    # 2. Approved / suitable resume selection.
    resume_ok = False
    resume_detail = ""
    has_approved_tailored = bool(
        preparation.use_tailored_resume
        and tailored is not None
        and tailored.is_approved
        and tailored.content_hash == tailored.approved_content_hash
    )
    if selected_resume is not None and selected_resume.processing_status == Resume.STATUS_COMPLETED:
        selected_score = None
        if rec is not None:
            for alt in rec.alternatives or []:
                if isinstance(alt, dict) and alt.get("resume_id") == str(selected_resume.id):
                    selected_score = alt.get("fit_score")
                    break

        is_recommended_match = rec is None or (
            rec.outcome == ResumeRecommendation.OUTCOME_RECOMMENDED
            and (
                rec.recommended_resume_id == selected_resume.id
                or (selected_score is not None and float(selected_score) >= MIN_SUITABLE_FIT_SCORE)
            )
        )
        if is_recommended_match or has_approved_tailored:
            resume_ok = True
            resume_detail = f"Using approved resume '{selected_resume.title}'."
        else:
            resume_detail = "No suitable resume met the minimum recommendation threshold for this role."
            blockers.append(resume_detail)
    elif rec is not None and rec.outcome == ResumeRecommendation.OUTCOME_NO_SUITABLE:
        resume_detail = "No suitable resume is available in your Resume Library."
        blockers.append(resume_detail)
    else:
        resume_detail = "Select a completed, readable resume from your Resume Library."
        missing_items.append(resume_detail)

    if resume_ok and preparation.use_tailored_resume:
        if tailored is None:
            resume_ok = False
            resume_detail = "Tailored resume option selected, but no proposal exists."
            missing_items.append(resume_detail)
        elif not tailored.is_approved or tailored.content_hash != tailored.approved_content_hash:
            resume_ok = False
            resume_detail = f"Tailored resume v{tailored.version_number} requires your explicit approval."
            required_approvals.append(resume_detail)
        else:
            resume_detail = f"Approved tailored resume v{tailored.version_number} (based on '{selected_resume.title}')."

    checklist.append({"key": "resume", "label": "Suitable resume approved", "passed": resume_ok, "detail": resume_detail})

    # 3 & 4 & 6. Application field mappings (required fields, conflicts, sensitive declarations).
    mappings = list(ApplicationFieldMapping.objects.filter(preparation=preparation).order_by("display_order"))
    missing_fields: list[str] = []
    conflict_fields: list[str] = []
    unapproved_sensitive_fields: list[str] = []

    for m in mappings:
        if m.is_sensitive:
            has_val = bool((m.display_value or "").strip())
            if m.is_required and not has_val:
                missing_items.append(f"Provide sensitive declaration: {m.field_label}.")
                unapproved_sensitive_fields.append(m.field_label)
            elif (m.is_required or has_val) and not m.is_approved:
                required_approvals.append(f"Approve sensitive declaration: {m.field_label}.")
                unapproved_sensitive_fields.append(m.field_label)
            continue

        if m.verification_status == ApplicationFieldMapping.VERIFICATION_CONFLICTING:
            conflicts.append(
                f"Conflict on {m.field_label}: resolve between Candidate Profile and resume value."
            )
            conflict_fields.append(m.field_label)
        elif m.is_required and m.verification_status == ApplicationFieldMapping.VERIFICATION_MISSING:
            missing_items.append(f"Missing required field: {m.field_label}.")
            missing_fields.append(m.field_label)

    checklist.append(
        {
            "key": "required_fields",
            "label": "Required application fields populated",
            "passed": not missing_fields,
            "detail": "All required fields mapped." if not missing_fields else f"Missing: {', '.join(missing_fields)}.",
        }
    )
    checklist.append(
        {
            "key": "conflicts",
            "label": "No unresolved conflicting facts",
            "passed": not conflict_fields,
            "detail": "No conflicts." if not conflict_fields else f"Conflicting: {', '.join(conflict_fields)}.",
        }
    )
    checklist.append(
        {
            "key": "sensitive_declarations",
            "label": "Sensitive declarations handled & approved",
            "passed": not unapproved_sensitive_fields,
            "detail": (
                "No unapproved sensitive declarations required."
                if not unapproved_sensitive_fields
                else f"Needs entry/approval: {', '.join(unapproved_sensitive_fields)}."
            ),
        }
    )

    # 5. Portal resume alignment / user confirmation.
    portal_comparison = compare_portal_resume_with_recommendation(
        portal_conn,
        selected_resume,
        destination_type=job.destination_type,
        destination_connector=job.destination_connector,
    )
    portal_ok = not portal_comparison.get("requires_user_action", False)
    if not portal_ok:
        reason = portal_comparison.get("action_required_reason") or portal_comparison.get("explanation") or "Portal resume confirmation required."
        if portal_comparison.get("comparison_result") == "mismatch":
            blockers.append(reason)
        else:
            required_approvals.append(reason)
    checklist.append(
        {
            "key": "portal_resume",
            "label": "Portal resume state verified or aligned",
            "passed": portal_ok,
            "detail": portal_comparison.get("explanation", ""),
        }
    )

    # 7. Application answers drafted, clarified, and approved.
    from .application_answers import compute_answer_text_hash

    answers = list(ApplicationAnswer.objects.filter(preparation=preparation).order_by("display_order"))
    unready_answers: list[str] = []
    unapproved_answers: list[str] = []
    for ans in answers:
        has_text = bool(ans.effective_answer)
        hash_mismatch = bool(
            ans.is_approved
            and ans.approved_text_hash
            and ans.approved_text_hash != compute_answer_text_hash(ans.effective_answer)
        )
        if not has_text or ans.status == ApplicationAnswer.STATUS_NEEDS_CLARIFICATION:
            missing_items.append(f"Provide/clarify answer for: {ans.question_text[:80]}")
            unready_answers.append(ans.question_key)
        elif not ans.is_approved or hash_mismatch:
            label = "Approve sensitive answer" if ans.is_sensitive else "Review and approve answer"
            required_approvals.append(f"{label}: {ans.question_text[:80]}")
            unapproved_answers.append(ans.question_key)

    checklist.append(
        {
            "key": "answers",
            "label": "Application answers clarified and approved",
            "passed": not unready_answers and not unapproved_answers,
            "detail": (
                "All application answers approved."
                if (not unready_answers and not unapproved_answers)
                else f"Pending answers ({len(unready_answers) + len(unapproved_answers)})."
            ),
        }
    )

    # Deduplicate lists preserving order.
    blockers = list(dict.fromkeys(blockers))
    missing_items = list(dict.fromkeys(missing_items))
    conflicts = list(dict.fromkeys(conflicts))
    required_approvals = list(dict.fromkeys(required_approvals))

    if blockers:
        status_val = ApplicationPreparation.STATUS_BLOCKED
    elif missing_items or conflicts:
        status_val = ApplicationPreparation.STATUS_NEEDS_USER_INPUT
    elif required_approvals:
        status_val = ApplicationPreparation.STATUS_NEEDS_APPROVAL
    else:
        status_val = ApplicationPreparation.STATUS_READY

    preparation.portal_connection = portal_conn
    preparation.portal_resume_status = portal_comparison.get("portal_resume_state", "unknown")
    preparation.portal_comparison = portal_comparison
    preparation.blockers = blockers
    preparation.missing_items = missing_items
    preparation.conflicts = conflicts
    preparation.required_approvals = required_approvals
    preparation.readiness_checklist = checklist
    preparation.status = status_val
    preparation.error_message = ""
    preparation.prepared_at = preparation.prepared_at or timezone.now()
    if persist:
        preparation.prepared_at = timezone.now()
        preparation.save()
    return preparation


def run_application_preparation(
    preparation: ApplicationPreparation,
    *,
    use_ai_answers: bool = False,
) -> ApplicationPreparation:
    """Execute end-to-end Phase 9 preparation for one job without modifying verified profile/portal state."""
    user = preparation.user
    job = preparation.canonical_job

    evaluation, _ = request_job_evaluation(user=user, job=job)
    if evaluation.status != JobEvaluation.STATUS_COMPLETED:
        evaluation = run_job_evaluation(evaluation)

    rec, _ = safe_request_resume_recommendation(user=user, job=job)
    if rec.status != ResumeRecommendation.STATUS_COMPLETED:
        rec = run_resume_recommendation(rec)

    selected_resume = preparation.selected_resume
    if (
        selected_resume is None
        or selected_resume.user_id != user.id
        or selected_resume.processing_status != Resume.STATUS_COMPLETED
    ):
        selected_resume = rec.recommended_resume

    tailored = preparation.tailored_resume
    if tailored is not None and tailored.status == TailoredResume.STATUS_REJECTED:
        preparation.use_tailored_resume = False

    cand = build_candidate_evidence_snapshot(user)
    job_snap = build_job_evidence_snapshot(job)
    input_state = compute_preparation_input_state(user, job)

    preparation.evaluation = evaluation
    preparation.resume_recommendation = rec
    preparation.selected_resume = selected_resume
    preparation.portal_connection = resolve_portal_connection_for_job(user, job)
    preparation.profile_hash = input_state["profile_hash"]
    preparation.preferences_hash = input_state["preferences_hash"]
    preparation.resumes_hash = input_state["resumes_hash"]
    preparation.job_content_hash = input_state["job_content_hash"]
    preparation.evaluation_hash = input_state["evaluation_hash"]
    preparation.portal_state_hash = input_state["portal_state_hash"]
    preparation.input_signature = input_state["input_signature"]
    preparation.save()

    build_application_field_mappings(
        preparation,
        user=user,
        job=job,
        cand=cand,
        selected_resume=selected_resume,
    )
    build_application_answers(
        preparation,
        user=user,
        job=job,
        cand=cand,
        job_snap=job_snap,
        evaluation=evaluation,
        use_ai=use_ai_answers,
    )

    return compute_preparation_readiness(preparation)


def request_application_preparation(
    *,
    user,
    job: CanonicalJob,
    refresh: bool = False,
) -> tuple[ApplicationPreparation, bool]:
    input_state = compute_preparation_input_state(user, job)
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_PREP_TASK_SECONDS)

    with transaction.atomic():
        prep, created = ApplicationPreparation.objects.get_or_create(
            user=user,
            canonical_job=job,
            defaults={
                "status": ApplicationPreparation.STATUS_NOT_STARTED,
                **input_state,
            },
        )
        if created:
            return prep, True

        prep = ApplicationPreparation.objects.select_for_update().get(pk=prep.pk)
        if prep.status == ApplicationPreparation.STATUS_PROCESSING and prep.updated_at >= stale_cutoff:
            return prep, False
        if prep.status == ApplicationPreparation.STATUS_NOT_STARTED and prep.updated_at >= stale_cutoff and not refresh:
            return prep, False

        is_stale = prep.input_signature != input_state["input_signature"] or prep.status == ApplicationPreparation.STATUS_STALE
        if (
            prep.status not in {
                ApplicationPreparation.STATUS_NOT_STARTED,
                ApplicationPreparation.STATUS_PROCESSING,
                ApplicationPreparation.STATUS_FAILED,
                ApplicationPreparation.STATUS_STALE,
            }
            and not is_stale
            and not refresh
        ):
            return prep, False

        prep.status = ApplicationPreparation.STATUS_NOT_STARTED
        prep.error_message = ""
        prep.profile_hash = input_state["profile_hash"]
        prep.preferences_hash = input_state["preferences_hash"]
        prep.resumes_hash = input_state["resumes_hash"]
        prep.job_content_hash = input_state["job_content_hash"]
        prep.evaluation_hash = input_state["evaluation_hash"]
        prep.portal_state_hash = input_state["portal_state_hash"]
        prep.input_signature = input_state["input_signature"]
        prep.save(
            update_fields=[
                "status",
                "error_message",
                "profile_hash",
                "preferences_hash",
                "resumes_hash",
                "job_content_hash",
                "evaluation_hash",
                "portal_state_hash",
                "input_signature",
                "updated_at",
            ]
        )
        return prep, True


def safe_request_application_preparation(*, user, job: CanonicalJob, refresh: bool = False) -> tuple[ApplicationPreparation, bool]:
    try:
        return request_application_preparation(user=user, job=job, refresh=refresh)
    except IntegrityError:
        return request_application_preparation(user=user, job=job, refresh=refresh)


def _user_from_instance(instance) -> int | None:
    if hasattr(instance, "user_id") and instance.user_id:
        return instance.user_id
    if hasattr(instance, "profile_id") and instance.profile_id:
        return getattr(instance.profile, "user_id", None)
    if hasattr(instance, "resume_id") and instance.resume_id:
        return getattr(instance.resume, "user_id", None)
    if hasattr(instance, "connection_id") and instance.connection_id:
        return getattr(instance.connection, "user_id", None)
    return None


def _invalidate_user_preparations(sender, instance, **kwargs) -> None:
    user_id = _user_from_instance(instance)
    if not user_id:
        return

    if sender in {
        CandidateProfile,
        Education,
        Skill,
        Experience,
        Internship,
        Project,
        Certification,
        Language,
        Resume,
        ResumeExtraction,
        ResumeIntelligence,
    }:
        for rec in ResumeRecommendation.objects.filter(
            user_id=user_id,
            status=ResumeRecommendation.STATUS_COMPLETED,
        ).select_related("user", "canonical_job"):
            from .resume_recommendation import compute_recommendation_input_state

            current = compute_recommendation_input_state(rec.user, rec.canonical_job)
            if rec.input_signature != current["input_signature"]:
                ResumeRecommendation.objects.filter(pk=rec.pk).update(status=ResumeRecommendation.STATUS_STALE)

    for prep in ApplicationPreparation.objects.filter(
        user_id=user_id,
        status__in=[
            ApplicationPreparation.STATUS_READY,
            ApplicationPreparation.STATUS_NEEDS_USER_INPUT,
            ApplicationPreparation.STATUS_NEEDS_APPROVAL,
            ApplicationPreparation.STATUS_BLOCKED,
        ],
    ).select_related("user", "canonical_job"):
        current = compute_preparation_input_state(prep.user, prep.canonical_job)
        if prep.input_signature != current["input_signature"]:
            ApplicationPreparation.objects.filter(pk=prep.pk).update(status=ApplicationPreparation.STATUS_STALE)


def _invalidate_job_preparations(sender, instance: CanonicalJob, **kwargs) -> None:
    for rec in ResumeRecommendation.objects.filter(
        canonical_job=instance,
        status=ResumeRecommendation.STATUS_COMPLETED,
    ).select_related("user", "canonical_job"):
        from .resume_recommendation import compute_recommendation_input_state

        current = compute_recommendation_input_state(rec.user, rec.canonical_job)
        if rec.input_signature != current["input_signature"]:
            ResumeRecommendation.objects.filter(pk=rec.pk).update(status=ResumeRecommendation.STATUS_STALE)

    for prep in ApplicationPreparation.objects.filter(
        canonical_job=instance,
        status__in=[
            ApplicationPreparation.STATUS_READY,
            ApplicationPreparation.STATUS_NEEDS_USER_INPUT,
            ApplicationPreparation.STATUS_NEEDS_APPROVAL,
            ApplicationPreparation.STATUS_BLOCKED,
        ],
    ).select_related("user", "canonical_job"):
        current = compute_preparation_input_state(prep.user, prep.canonical_job)
        if prep.input_signature != current["input_signature"]:
            ApplicationPreparation.objects.filter(pk=prep.pk).update(status=ApplicationPreparation.STATUS_STALE)


_PREP_SIGNALS_REGISTERED = False


def register_preparation_signals() -> None:
    global _PREP_SIGNALS_REGISTERED
    if _PREP_SIGNALS_REGISTERED:
        return

    user_models = [
        CandidateProfile,
        Education,
        Skill,
        Experience,
        Internship,
        Project,
        Certification,
        Language,
        JobPreference,
        Resume,
        ResumeExtraction,
        ResumeIntelligence,
        JobEvaluation,
        PortalConnection,
        PortalResumeState,
    ]
    for model in user_models:
        post_save.connect(_invalidate_user_preparations, sender=model, weak=False)
        post_delete.connect(_invalidate_user_preparations, sender=model, weak=False)

    post_save.connect(_invalidate_job_preparations, sender=CanonicalJob, weak=False)
    _PREP_SIGNALS_REGISTERED = True
