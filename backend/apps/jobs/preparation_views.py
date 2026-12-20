import re
import uuid

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ai.types import AIServiceError, safe_ai_error_message
from apps.preferences.models import JobPreference
from apps.resumes.models import Resume
from apps.resumes.storage import ResumeStorageError, get_resume_storage

from .application_answers import (
    generate_answer_payload,
    is_sensitive_question_text,
    update_answer_response,
)
from .application_mapping import build_application_field_mappings
from .evaluation_evidence import build_candidate_evidence_snapshot, build_job_evidence_snapshot
from .execution import (
    resolve_uncertain_execution,
    skip_application_execution,
    start_application_execution,
)
from .execution_auth import (
    ExecutionPreconditionError,
    authorize_preparation_execution,
    cleanup_expired_application_executions,
)
from .models import (
    ApplicationAnswer,
    ApplicationExecution,
    ApplicationFieldMapping,
    ApplicationPreparation,
    CanonicalJob,
    ResumeRecommendation,
    TailoredResume,
)
from .preparation import (
    compute_preparation_readiness,
    safe_request_application_preparation,
)
from .preparation_serializers import (
    ApplicationAnswerSerializer,
    ApplicationExecutionAuthorizeSerializer,
    ApplicationExecutionResolveSerializer,
    ApplicationExecutionSkipSerializer,
    ApplicationExecutionStartSerializer,
    ApplicationPreparationDetailSerializer,
    ApplicationPreparationPatchSerializer,
    PrepareApplicationRequestSerializer,
    RegenerateAnswerRequestSerializer,
    ResumeRecommendationRequestSerializer,
    ResumeRecommendationSerializer,
    TailoredResumeCreateSerializer,
    TailoredResumeRejectSerializer,
    TailoredResumeSerializer,
    TailoredResumeUpdateSerializer,
    build_execution_preview_payload,
)
from .resume_recommendation import safe_request_resume_recommendation
from .resume_tailoring import (
    approve_tailored_resume,
    create_or_reuse_tailored_resume,
    reject_tailored_resume,
    render_tailored_docx_bytes,
    render_tailored_pdf_bytes,
    render_tailored_plain_text,
    update_tailored_resume_proposal,
)
from .tasks import (
    enqueue_application_execution,
    enqueue_application_preparation,
    enqueue_regenerate_answer,
    enqueue_resume_recommendation,
    enqueue_tailor_resume,
)


def _preparation_detail_queryset():
    return ApplicationPreparation.objects.select_related(
        "canonical_job",
        "canonical_job__analysis",
        "evaluation",
        "resume_recommendation",
        "resume_recommendation__recommended_resume",
        "selected_resume",
        "tailored_resume",
        "tailored_resume__source_resume",
        "portal_connection",
        "execution",
    ).prefetch_related("field_mappings", "answers")


class JobResumeRecommendationView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        rec = get_object_or_404(
            ResumeRecommendation.objects.select_related("recommended_resume", "canonical_job"),
            user=request.user,
            canonical_job=job,
        )
        return Response(ResumeRecommendationSerializer(rec).data)

    def post(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        serializer = ResumeRecommendationRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        refresh = serializer.validated_data.get("refresh", False)

        rec, should_enqueue = safe_request_resume_recommendation(
            user=request.user,
            job=job,
            refresh=refresh,
        )
        if should_enqueue:
            enqueue_resume_recommendation(str(rec.id), force=refresh)

        payload = ResumeRecommendationSerializer(rec).data
        payload["reused"] = not should_enqueue and rec.status == ResumeRecommendation.STATUS_COMPLETED
        http_status = (
            status.HTTP_202_ACCEPTED
            if should_enqueue or rec.status in {ResumeRecommendation.STATUS_PENDING, ResumeRecommendation.STATUS_PROCESSING}
            else status.HTTP_200_OK
        )
        return Response(payload, status=http_status)


class JobTailoredResumeListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        versions = TailoredResume.objects.filter(
            user=request.user,
            canonical_job=job,
        ).select_related("source_resume")
        return Response({"results": TailoredResumeSerializer(versions, many=True).data})

    def post(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        serializer = TailoredResumeCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        source_resume = None
        if data.get("source_resume_id"):
            source_resume = get_object_or_404(Resume, pk=data["source_resume_id"], user=request.user)
        else:
            rec = ResumeRecommendation.objects.filter(user=request.user, canonical_job=job).select_related("recommended_resume").first()
            if rec and rec.recommended_resume:
                source_resume = rec.recommended_resume
            else:
                source_resume = (
                    Resume.objects.filter(user=request.user, processing_status=Resume.STATUS_COMPLETED)
                    .order_by("-is_preferred", "-updated_at")
                    .first()
                )

        if source_resume is None:
            return Response(
                {"detail": "No completed resume is available in your Resume Library to tailor."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if source_resume.processing_status != Resume.STATUS_COMPLETED:
            return Response(
                {"detail": f"Resume '{source_resume.title}' is not processed yet and cannot be tailored."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        tailored, should_enqueue = create_or_reuse_tailored_resume(
            user=request.user,
            job=job,
            source_resume=source_resume,
            refresh=data.get("refresh", False),
        )
        if should_enqueue:
            enqueue_tailor_resume(str(tailored.id), use_ai=data.get("use_ai", True))

        payload = TailoredResumeSerializer(tailored).data
        payload["reused"] = not should_enqueue and tailored.status in {
            TailoredResume.STATUS_PROPOSED,
            TailoredResume.STATUS_APPROVED,
        }
        http_status = (
            status.HTTP_202_ACCEPTED
            if should_enqueue or tailored.status in {TailoredResume.STATUS_PENDING, TailoredResume.STATUS_PROCESSING}
            else status.HTTP_200_OK
        )
        return Response(payload, status=http_status)


class TailoredResumeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, resume_id):
        tailored = get_object_or_404(
            TailoredResume.objects.select_related("source_resume", "canonical_job"),
            pk=resume_id,
            user=request.user,
        )
        return Response(TailoredResumeSerializer(tailored).data)

    def patch(self, request, resume_id):
        tailored = get_object_or_404(
            TailoredResume.objects.select_related("source_resume", "canonical_job"),
            pk=resume_id,
            user=request.user,
        )
        serializer = TailoredResumeUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        updated = update_tailored_resume_proposal(
            tailored,
            proposed_title=data.get("proposed_title"),
            proposed_sections=data.get("proposed_sections"),
        )
        for prep in ApplicationPreparation.objects.filter(tailored_resume=updated):
            compute_preparation_readiness(prep)
        return Response(TailoredResumeSerializer(updated).data)


class TailoredResumeApproveView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, resume_id):
        tailored = get_object_or_404(
            TailoredResume.objects.select_related("source_resume", "canonical_job"),
            pk=resume_id,
            user=request.user,
        )
        if tailored.status in {TailoredResume.STATUS_PENDING, TailoredResume.STATUS_PROCESSING, TailoredResume.STATUS_FAILED}:
            return Response(
                {"detail": f"Tailored resume cannot be approved while in '{tailored.status}' state."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        approved = approve_tailored_resume(tailored)
        prep = ApplicationPreparation.objects.filter(user=request.user, canonical_job=approved.canonical_job).first()
        if prep is not None:
            prep.tailored_resume = approved
            prep.use_tailored_resume = True
            if approved.source_resume:
                prep.selected_resume = approved.source_resume
            prep.save(update_fields=["tailored_resume", "use_tailored_resume", "selected_resume", "updated_at"])
            compute_preparation_readiness(prep)
        return Response(TailoredResumeSerializer(approved).data)


class TailoredResumeRejectView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, resume_id):
        tailored = get_object_or_404(
            TailoredResume.objects.select_related("source_resume", "canonical_job"),
            pk=resume_id,
            user=request.user,
        )
        serializer = TailoredResumeRejectSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        rejected = reject_tailored_resume(tailored, reason=serializer.validated_data.get("reason", ""))
        prep = ApplicationPreparation.objects.filter(user=request.user, canonical_job=rejected.canonical_job).first()
        if prep is not None:
            if prep.tailored_resume_id == rejected.id:
                prep.use_tailored_resume = False
                prep.save(update_fields=["use_tailored_resume", "updated_at"])
            compute_preparation_readiness(prep)
        return Response(TailoredResumeSerializer(rejected).data)


class TailoredResumeDownloadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, resume_id):
        tailored = get_object_or_404(
            TailoredResume.objects.select_related("source_resume", "canonical_job"),
            pk=resume_id,
            user=request.user,
        )
        if not tailored.is_approved or tailored.content_hash != tailored.approved_content_hash:
            return Response(
                {"detail": "Approve this tailored resume before downloading the finalized artifact."},
                status=status.HTTP_409_CONFLICT,
            )

        export_fmt = (request.query_params.get("export") or "docx").strip().lower()
        if export_fmt not in {"docx", "pdf", "txt"}:
            return Response(
                {"detail": "Supported export formats are 'docx', 'pdf', and 'txt'."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if export_fmt == "docx":
            content_bytes: bytes | None = None
            if tailored.storage_key and tailored.storage_key.endswith(".docx"):
                try:
                    content_bytes = get_resume_storage(tailored.storage_backend or None).read(tailored.storage_key)
                except ResumeStorageError:
                    content_bytes = None
            if content_bytes is None:
                content_bytes = render_tailored_docx_bytes(tailored)
            mime_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif export_fmt == "pdf":
            content_bytes = render_tailored_pdf_bytes(tailored)
            mime_type = "application/pdf"
        else:
            text = tailored.proposed_plain_text or render_tailored_plain_text(
                proposed_title=tailored.proposed_title,
                proposed_sections=tailored.proposed_sections,
                source_resume_title=tailored.source_resume.title if tailored.source_resume else "Library Resume",
                job_title=tailored.canonical_job.title,
                company_name=tailored.canonical_job.company_name,
            )
            content_bytes = text.encode("utf-8")
            mime_type = "text/plain; charset=utf-8"

        safe_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", tailored.canonical_job.title.lower()).strip("-") or "resume"
        filename = f"tailored-{safe_slug[:40]}-v{tailored.version_number}.{export_fmt}"
        response = HttpResponse(content_bytes, content_type=mime_type)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


class JobPrepareApplicationView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        serializer = PrepareApplicationRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        refresh = serializer.validated_data.get("refresh", False)
        use_ai_answers = serializer.validated_data.get("use_ai_answers", False)

        prep, should_enqueue = safe_request_application_preparation(
            user=request.user,
            job=job,
            refresh=refresh,
        )
        if should_enqueue:
            enqueue_application_preparation(
                str(prep.id),
                force=refresh,
                use_ai_answers=use_ai_answers,
            )

        prep = _preparation_detail_queryset().get(pk=prep.pk)

        payload = ApplicationPreparationDetailSerializer(prep).data
        payload["reused"] = not should_enqueue and prep.status not in {
            ApplicationPreparation.STATUS_NOT_STARTED,
            ApplicationPreparation.STATUS_PROCESSING,
        }
        http_status = (
            status.HTTP_202_ACCEPTED
            if should_enqueue or prep.status in {ApplicationPreparation.STATUS_NOT_STARTED, ApplicationPreparation.STATUS_PROCESSING}
            else status.HTTP_200_OK
        )
        return Response(payload, status=http_status)


class JobApplicationPreparationDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        prep = get_object_or_404(
            _preparation_detail_queryset(),
            user=request.user,
            canonical_job=job,
        )
        return Response(ApplicationPreparationDetailSerializer(prep).data)


class ApplicationPreparationDetailPatchView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, preparation_id):
        prep = get_object_or_404(
            _preparation_detail_queryset(),
            pk=preparation_id,
            user=request.user,
        )
        return Response(ApplicationPreparationDetailSerializer(prep).data)

    def patch(self, request, preparation_id):
        serializer = ApplicationPreparationPatchSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        new_question_spec = None
        if "new_question" in data:
            nq = data["new_question"]
            prep_snapshot = get_object_or_404(
                ApplicationPreparation.objects.select_related("canonical_job", "evaluation"),
                pk=preparation_id,
                user=request.user,
            )
            q_text = nq["question_text"].strip()
            q_cat = nq.get("question_category", "general")
            is_sens = is_sensitive_question_text(q_text)
            q_key = f"custom_{uuid.uuid4().hex[:8]}"
            cand = build_candidate_evidence_snapshot(request.user)
            job_snap = build_job_evidence_snapshot(prep_snapshot.canonical_job)
            pref = JobPreference.objects.filter(user=request.user).first()
            try:
                ai_payload = generate_answer_payload(
                    user=request.user,
                    question_key=q_key,
                    question_text=q_text,
                    question_category="sensitive_legal" if is_sens else q_cat,
                    is_sensitive=is_sens,
                    cand=cand,
                    job_snap=job_snap,
                    evaluation=prep_snapshot.evaluation,
                    pref=pref,
                    use_ai=bool(nq.get("use_ai", False)),
                )
            except AIServiceError as exc:
                return Response({"detail": safe_ai_error_message(exc)}, status=status.HTTP_400_BAD_REQUEST)
            new_question_spec = {
                "question_key": q_key,
                "question_text": q_text,
                "question_category": "sensitive_legal" if is_sens else q_cat,
                "payload": ai_payload,
            }

        with transaction.atomic():
            prep = get_object_or_404(
                ApplicationPreparation.objects.select_for_update(of=("self",)).select_related(
                    "canonical_job",
                    "evaluation",
                    "resume_recommendation",
                    "selected_resume",
                    "tailored_resume",
                    "portal_connection",
                ),
                pk=preparation_id,
                user=request.user,
            )

            selected_resume_changed = False
            if "selected_resume_id" in data:
                selected_resume_changed = prep.selected_resume_id != (
                    data["selected_resume_id"].id if data["selected_resume_id"] else None
                )
                prep.selected_resume = data["selected_resume_id"]
                if (
                    prep.tailored_resume
                    and prep.selected_resume
                    and prep.tailored_resume.source_resume_id != prep.selected_resume.id
                ):
                    prep.use_tailored_resume = False

            if "use_tailored_resume" in data:
                want_tailored = data["use_tailored_resume"]
                if want_tailored:
                    latest_approved = (
                        TailoredResume.objects.filter(
                            user=request.user,
                            canonical_job=prep.canonical_job,
                            is_approved=True,
                        )
                        .order_by("-version_number")
                        .first()
                    )
                    if (
                        prep.tailored_resume
                        and prep.tailored_resume.is_approved
                        and prep.tailored_resume.content_hash == prep.tailored_resume.approved_content_hash
                    ):
                        target_tailored = prep.tailored_resume
                    elif (
                        latest_approved is not None
                        and latest_approved.content_hash == latest_approved.approved_content_hash
                    ):
                        target_tailored = latest_approved
                    else:
                        return Response(
                            {"detail": "Approve a tailored resume before enabling it for preparation."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    prep.tailored_resume = target_tailored
                prep.use_tailored_resume = want_tailored

            prep.save()

            if selected_resume_changed:
                cand_snapshot = build_candidate_evidence_snapshot(request.user)
                build_application_field_mappings(
                    prep,
                    user=request.user,
                    job=prep.canonical_job,
                    cand=cand_snapshot,
                    selected_resume=prep.selected_resume,
                )

            for f_upd in data.get("field_updates") or []:
                mapping = ApplicationFieldMapping.objects.filter(
                    preparation=prep,
                    field_key=f_upd["field_key"],
                ).first()
                if mapping is None:
                    return Response(
                        {"detail": f"Unknown field mapping '{f_upd['field_key']}'."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if "display_value" in f_upd:
                    new_val = f_upd["display_value"].strip()
                    mapping.display_value = new_val
                    mapping.mapped_value = {"value": new_val} if new_val else {}
                    mapping.source_type = (
                        ApplicationFieldMapping.SOURCE_USER_OVERRIDE
                        if new_val
                        else ApplicationFieldMapping.SOURCE_MISSING
                    )
                    mapping.source_reference = "User entry on preparation" if new_val else ""
                    if mapping.is_sensitive:
                        mapping.is_approved = False
                        mapping.verification_status = ApplicationFieldMapping.VERIFICATION_REQUIRES_APPROVAL
                    else:
                        mapping.verification_status = (
                            ApplicationFieldMapping.VERIFICATION_USER_CONFIRMED
                            if new_val
                            else ApplicationFieldMapping.VERIFICATION_MISSING
                        )
                        mapping.conflict_details = {}
                if "is_approved" in f_upd:
                    if f_upd["is_approved"] and not (mapping.display_value or "").strip():
                        return Response(
                            {"detail": f"Provide a value for '{mapping.field_label}' before approving."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    mapping.is_approved = f_upd["is_approved"]
                    if f_upd["is_approved"]:
                        mapping.verification_status = ApplicationFieldMapping.VERIFICATION_USER_CONFIRMED
                        mapping.source_type = ApplicationFieldMapping.SOURCE_USER_OVERRIDE
                    elif mapping.is_sensitive:
                        mapping.verification_status = ApplicationFieldMapping.VERIFICATION_REQUIRES_APPROVAL
                mapping.save()

            for a_upd in data.get("answer_updates") or []:
                qs = ApplicationAnswer.objects.filter(preparation=prep)
                if a_upd.get("id"):
                    ans = qs.filter(pk=a_upd["id"]).first()
                else:
                    ans = qs.filter(question_key=a_upd.get("question_key")).first()
                if ans is None:
                    return Response(
                        {"detail": "Specified application answer was not found on this preparation."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                try:
                    update_answer_response(
                        ans,
                        edited_answer=a_upd.get("edited_answer"),
                        approve=a_upd.get("is_approved"),
                    )
                except ValueError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

            if new_question_spec is not None:
                nq_payload = new_question_spec["payload"]
                ApplicationAnswer.objects.create(
                    preparation=prep,
                    user=request.user,
                    canonical_job=prep.canonical_job,
                    question_key=new_question_spec["question_key"],
                    question_text=new_question_spec["question_text"],
                    question_category=new_question_spec["question_category"],
                    draft_answer=nq_payload["draft_answer"],
                    supporting_evidence=nq_payload["supporting_evidence"],
                    source_fields=nq_payload["source_fields"],
                    status=nq_payload["status"],
                    is_sensitive=nq_payload["is_sensitive"],
                    requires_user_approval=nq_payload["requires_user_approval"],
                    clarification_prompt=nq_payload["clarification_prompt"],
                    ai_used=nq_payload["ai_used"],
                    prompt_version=nq_payload["prompt_version"],
                    ai_provider=nq_payload["ai_provider"],
                    ai_model=nq_payload["ai_model"],
                    evidence_warnings=nq_payload["evidence_warnings"],
                    display_order=ApplicationAnswer.objects.filter(preparation=prep).count() + 1,
                )

            compute_preparation_readiness(prep)

        refreshed = _preparation_detail_queryset().get(pk=prep.pk)
        return Response(ApplicationPreparationDetailSerializer(refreshed).data)


class ApplicationPreparationRefreshView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, preparation_id):
        prep = get_object_or_404(
            ApplicationPreparation.objects.select_related("canonical_job"),
            pk=preparation_id,
            user=request.user,
        )
        serializer = PrepareApplicationRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        use_ai_answers = serializer.validated_data.get("use_ai_answers", False)

        updated_prep, should_enqueue = safe_request_application_preparation(
            user=request.user,
            job=prep.canonical_job,
            refresh=True,
        )
        if should_enqueue:
            enqueue_application_preparation(
                str(updated_prep.id),
                force=True,
                use_ai_answers=use_ai_answers,
            )

        refreshed = _preparation_detail_queryset().get(pk=updated_prep.pk)
        return Response(
            ApplicationPreparationDetailSerializer(refreshed).data,
            status=status.HTTP_202_ACCEPTED if should_enqueue else status.HTTP_200_OK,
        )


class ApplicationAnswerRegenerateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, preparation_id, answer_id):
        prep = get_object_or_404(ApplicationPreparation, pk=preparation_id, user=request.user)
        ans = get_object_or_404(ApplicationAnswer, pk=answer_id, preparation=prep, user=request.user)
        serializer = RegenerateAnswerRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)

        enqueue_regenerate_answer(str(ans.id), use_ai=serializer.validated_data.get("use_ai", True))
        return Response(ApplicationAnswerSerializer(ans).data, status=status.HTTP_202_ACCEPTED)


def _get_user_prep_for_execution(user, preparation_id):
    return get_object_or_404(
        _preparation_detail_queryset(),
        pk=preparation_id,
        user=user,
    )


def _execution_error_response(exc: ExecutionPreconditionError) -> Response:
    payload: dict = {"detail": str(exc), "code": exc.code}
    if exc.details:
        payload["details"] = exc.details
    return Response(payload, status=exc.http_status)


class ApplicationExecutionDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, preparation_id):
        cleanup_expired_application_executions(user=request.user)
        prep = _get_user_prep_for_execution(request.user, preparation_id)
        ex = ApplicationExecution.objects.filter(preparation=prep, user=request.user).first()
        return Response(build_execution_preview_payload(prep, ex))

    def delete(self, request, preparation_id):
        prep = _get_user_prep_for_execution(request.user, preparation_id)
        with transaction.atomic():
            ex = (
                ApplicationExecution.objects.select_for_update(of=("self",))
                .filter(preparation=prep, user=request.user)
                .first()
            )
            if ex is not None:
                if ex.status in {ApplicationExecution.STATUS_QUEUED, ApplicationExecution.STATUS_EXECUTING}:
                    return Response(
                        {"detail": "Cannot clear temporary result while execution is in progress."},
                        status=status.HTTP_409_CONFLICT,
                    )
                if ex.retry_blocked or ex.status == ApplicationExecution.STATUS_UNCERTAIN:
                    return Response(
                        {"detail": "Resolve the uncertain submission outcome explicitly before clearing."},
                        status=status.HTTP_409_CONFLICT,
                    )
                if ex.status == ApplicationExecution.STATUS_CONFIRMED:
                    return Response(
                        {
                            "detail": (
                                "Confirmed submission records remain protected during this session to prevent duplicate "
                                "submissions. Create a fresh preparation workflow if applying to a new role."
                            )
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                ex.delete()
        return Response(build_execution_preview_payload(prep, None))


class ApplicationExecutionAuthorizeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, preparation_id):
        prep = _get_user_prep_for_execution(request.user, preparation_id)
        serializer = ApplicationExecutionAuthorizeSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            ex = authorize_preparation_execution(
                prep,
                expected_content_hash=serializer.validated_data.get("expected_content_hash", ""),
                sensitive_acknowledged=serializer.validated_data.get("sensitive_acknowledged", False),
            )
        except ExecutionPreconditionError as exc:
            return _execution_error_response(exc)
        return Response(build_execution_preview_payload(prep, ex), status=status.HTTP_200_OK)


class ApplicationExecutionStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, preparation_id):
        prep = _get_user_prep_for_execution(request.user, preparation_id)
        serializer = ApplicationExecutionStartSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            ex = start_application_execution(
                prep,
                expected_content_hash=serializer.validated_data.get("expected_content_hash", ""),
            )
        except ExecutionPreconditionError as exc:
            return _execution_error_response(exc)
        enqueue_application_execution(str(ex.id))
        ex.refresh_from_db()
        return Response(build_execution_preview_payload(prep, ex), status=status.HTTP_202_ACCEPTED)


class ApplicationExecutionSkipView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, preparation_id):
        prep = _get_user_prep_for_execution(request.user, preparation_id)
        serializer = ApplicationExecutionSkipSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            ex = skip_application_execution(
                prep,
                reason=serializer.validated_data.get("reason", ""),
            )
        except ExecutionPreconditionError as exc:
            return _execution_error_response(exc)
        return Response(build_execution_preview_payload(prep, ex), status=status.HTTP_200_OK)


class ApplicationExecutionResolveUncertainView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, preparation_id):
        prep = _get_user_prep_for_execution(request.user, preparation_id)
        ex = get_object_or_404(ApplicationExecution, preparation=prep, user=request.user)
        serializer = ApplicationExecutionResolveSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        try:
            updated = resolve_uncertain_execution(
                ex,
                action=serializer.validated_data["action"],
                confirmation_reference=serializer.validated_data.get("confirmation_reference", ""),
                notes=serializer.validated_data.get("notes", ""),
            )
        except ExecutionPreconditionError as exc:
            return _execution_error_response(exc)
        return Response(build_execution_preview_payload(prep, updated), status=status.HTTP_200_OK)
