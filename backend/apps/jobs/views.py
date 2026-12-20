from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .analyzer import STALE_JOB_TASK_SECONDS, request_job_analysis
from .connectors import get_connector
from .connectors.base import (
    ConnectorError,
    SessionExpiredError,
    UnsupportedConnectorError,
)
from .discovery import (
    create_discovery_run,
    get_connector_catalog_for_user,
    get_or_create_schedule,
    refresh_single_job,
)
from .evaluation import (
    STALE_EVAL_TASK_SECONDS,
    compute_user_evaluation_base_state,
    request_job_evaluation,
)
from .models import CanonicalJob, DiscoveryRun, JobDescriptionAnalysis, JobEvaluation
from .serializers import (
    CanonicalJobDetailSerializer,
    CanonicalJobListSerializer,
    DiscoveryRunSerializer,
    DiscoveryRunTriggerSerializer,
    DiscoveryScheduleSerializer,
    JobDescriptionDetailSerializer,
    JobDescriptionListSerializer,
    JobDescriptionSubmitSerializer,
    JobEvaluationDetailSerializer,
    JobEvaluationListSerializer,
    JobEvaluationRequestSerializer,
    JobSourceListingSerializer,
)
from .tasks import enqueue_discovery_run, enqueue_job_analysis, enqueue_job_evaluation


class JobDescriptionAnalysisListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        analyses = JobDescriptionAnalysis.objects.filter(user=request.user)[:30]
        return Response(JobDescriptionListSerializer(analyses, many=True).data)

    def post(self, request):
        serializer = JobDescriptionSubmitSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        analysis, should_enqueue = request_job_analysis(
            user=request.user,
            raw_description=data["raw_description"],
            source_type=JobDescriptionAnalysis.SOURCE_PASTED,
            title_hint=data["title_hint"],
            company_hint=data["company_hint"],
            refresh=data["refresh"],
        )
        if should_enqueue:
            enqueue_job_analysis(str(analysis.id), force=data["refresh"])
            analysis.refresh_from_db()
            return Response(JobDescriptionDetailSerializer(analysis).data, status=status.HTTP_202_ACCEPTED)

        http_status = (
            status.HTTP_202_ACCEPTED
            if analysis.status in {JobDescriptionAnalysis.STATUS_PENDING, JobDescriptionAnalysis.STATUS_PROCESSING}
            else status.HTTP_200_OK
        )
        return Response(JobDescriptionDetailSerializer(analysis).data, status=http_status)


class JobDescriptionAnalysisDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, analysis_id):
        analysis = get_object_or_404(JobDescriptionAnalysis, pk=analysis_id, user=request.user)
        return Response(JobDescriptionDetailSerializer(analysis).data)

    def delete(self, request, analysis_id):
        analysis = get_object_or_404(JobDescriptionAnalysis, pk=analysis_id, user=request.user)
        analysis.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class JobDescriptionAnalysisRetryView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, analysis_id):
        stale_cutoff = timezone.now() - timedelta(seconds=STALE_JOB_TASK_SECONDS)
        with transaction.atomic():
            analysis = get_object_or_404(
                JobDescriptionAnalysis.objects.select_for_update(),
                pk=analysis_id,
                user=request.user,
            )
            is_active = (
                analysis.status in {JobDescriptionAnalysis.STATUS_PENDING, JobDescriptionAnalysis.STATUS_PROCESSING}
                and analysis.updated_at >= stale_cutoff
            )
            if is_active:
                return Response(JobDescriptionDetailSerializer(analysis).data, status=status.HTTP_202_ACCEPTED)
            analysis.status = JobDescriptionAnalysis.STATUS_PENDING
            analysis.error_message = ""
            analysis.save(update_fields=["status", "error_message", "updated_at"])
            enqueue_job_analysis(str(analysis.id), force=True)
        analysis.refresh_from_db()

        return Response(JobDescriptionDetailSerializer(analysis).data, status=status.HTTP_202_ACCEPTED)


class DiscoveredJobPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 50


def _parse_filter_date(raw: str, param_name: str):
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError({param_name: f"'{param_name}' must use YYYY-MM-DD format."}) from exc


class DiscoveryConnectorCatalogView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        connectors = get_connector_catalog_for_user(request.user)
        alerts = [
            {"portal": c["key"], "name": c["name"], "message": c["connection_message"]}
            for c in connectors
            if c["connection_state"] == "session_expired"
        ]
        return Response(
            {
                "connectors": connectors,
                "reconnection_alerts": alerts,
                "total_discovered_jobs": CanonicalJob.objects.filter(user=request.user).count(),
                "total_evaluated_jobs": JobEvaluation.objects.filter(
                    user=request.user,
                    status__in={JobEvaluation.STATUS_COMPLETED, JobEvaluation.STATUS_STALE},
                ).count(),
            }
        )


class DiscoveryScheduleView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        schedule = get_or_create_schedule(request.user)
        return Response(DiscoveryScheduleSerializer(schedule).data)

    def patch(self, request):
        schedule = get_or_create_schedule(request.user)
        serializer = DiscoveryScheduleSerializer(schedule, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        saved = serializer.save()

        if saved.is_enabled:
            if (
                saved.next_run_at is None
                or "is_enabled" in serializer.validated_data
                or "interval_minutes" in serializer.validated_data
            ):
                saved.next_run_at = timezone.now() + timedelta(minutes=saved.interval_minutes)
                saved.save(update_fields=["next_run_at", "updated_at"])
        elif saved.next_run_at is not None:
            saved.next_run_at = None
            saved.save(update_fields=["next_run_at", "updated_at"])

        return Response(DiscoveryScheduleSerializer(saved).data)


class DiscoverySchedulePauseView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        schedule = get_or_create_schedule(request.user)
        schedule.is_enabled = False
        schedule.next_run_at = None
        schedule.save(update_fields=["is_enabled", "next_run_at", "updated_at"])
        return Response(DiscoveryScheduleSerializer(schedule).data)


class DiscoveryScheduleResumeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        schedule = get_or_create_schedule(request.user)
        schedule.is_enabled = True
        schedule.next_run_at = timezone.now() + timedelta(minutes=schedule.interval_minutes)
        schedule.save(update_fields=["is_enabled", "next_run_at", "updated_at"])
        return Response(DiscoveryScheduleSerializer(schedule).data)


class DiscoveryRunListCreateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        runs = DiscoveryRun.objects.filter(user=request.user).prefetch_related("source_results")[:20]
        return Response(DiscoveryRunSerializer(runs, many=True).data)

    def post(self, request):
        serializer = DiscoveryRunTriggerSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        sources = serializer.validated_data.get("sources")
        try:
            run, created = create_discovery_run(
                request.user,
                sources=sources,
                trigger_type=DiscoveryRun.TRIGGER_MANUAL,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if created:
            enqueue_discovery_run(run)
        run = DiscoveryRun.objects.prefetch_related("source_results").get(pk=run.pk)
        return Response(DiscoveryRunSerializer(run).data, status=status.HTTP_202_ACCEPTED)


class DiscoveryRunDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, run_id):
        run = get_object_or_404(
            DiscoveryRun.objects.prefetch_related("source_results"),
            pk=run_id,
            user=request.user,
        )
        return Response(DiscoveryRunSerializer(run).data)


def _parse_score_param(raw: str, param_name: str) -> float | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError as exc:
        raise ValidationError({param_name: f"'{param_name}' must be a valid number between 0 and 100."}) from exc
    if val < 0.0 or val > 100.0:
        raise ValidationError({param_name: f"'{param_name}' must be between 0 and 100."})
    return val


def _parse_evaluation_filters(params, *, status_param: str = "status") -> dict:
    valid_elig = {c[0] for c in JobEvaluation.ELIGIBILITY_CHOICES}
    valid_prio = {c[0] for c in JobEvaluation.PRIORITY_CHOICES}
    valid_status = {c[0] for c in JobEvaluation.STATUS_CHOICES}

    eligibility = (params.get("eligibility") or "").strip().lower()
    if eligibility and eligibility not in valid_elig:
        raise ValidationError({"eligibility": f"Unsupported eligibility filter '{eligibility}'."})

    priority = (params.get("priority") or "").strip().lower()
    if priority and priority not in valid_prio:
        raise ValidationError({"priority": f"Unsupported priority filter '{priority}'."})

    eval_status = (params.get(status_param) or "").strip().lower()
    if eval_status and eval_status not in valid_status:
        raise ValidationError({status_param: f"Unsupported evaluation status '{eval_status}'."})

    min_score = _parse_score_param(params.get("min_score") or "", "min_score")
    max_score = _parse_score_param(params.get("max_score") or "", "max_score")
    if min_score is not None and max_score is not None and min_score > max_score:
        raise ValidationError({"min_score": "'min_score' cannot exceed 'max_score'."})

    return {
        "eligibility": eligibility,
        "priority": priority,
        "status": eval_status,
        "min_score": min_score,
        "max_score": max_score,
    }


class CanonicalJobListView(APIView):
    permission_classes = [IsAuthenticated]
    pagination_class = DiscoveredJobPagination

    def get(self, request):
        qs = (
            CanonicalJob.objects.filter(user=request.user)
            .select_related("analysis")
            .prefetch_related(
                "source_listings",
                "evaluations",
                "application_preparations",
                "application_preparations__selected_resume",
            )
        )
        params = request.query_params

        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(company_name__icontains=q) | Q(description__icontains=q))

        source = (params.get("source") or "").strip()
        if source:
            qs = qs.filter(Q(primary_source=source) | Q(source_listings__source=source)).distinct()

        company = (params.get("company") or "").strip()
        if company:
            qs = qs.filter(company_name__icontains=company)

        role = (params.get("role") or params.get("title") or "").strip()
        if role:
            qs = qs.filter(title__icontains=role)

        location = (params.get("location") or "").strip()
        if location:
            qs = qs.filter(location__icontains=location)

        work_arrangement = (params.get("work_arrangement") or "").strip()
        if work_arrangement:
            qs = qs.filter(work_arrangement=work_arrangement)

        employment_type = (params.get("employment_type") or "").strip()
        if employment_type:
            qs = qs.filter(employment_type=employment_type)

        desc_status = (params.get("description_status") or "").strip()
        if desc_status:
            qs = qs.filter(description_status=desc_status)

        pub_after = _parse_filter_date(params.get("published_after") or "", "published_after")
        if pub_after is not None:
            qs = qs.filter(published_at__date__gte=pub_after)

        disc_after = _parse_filter_date(params.get("discovered_after") or "", "discovered_after")
        if disc_after is not None:
            qs = qs.filter(first_discovered_at__date__gte=disc_after)

        eval_filters = _parse_evaluation_filters(params, status_param="evaluation_status")
        if eval_filters["eligibility"]:
            qs = qs.filter(evaluations__user=request.user, evaluations__eligibility_status=eval_filters["eligibility"])
        if eval_filters["priority"]:
            qs = qs.filter(evaluations__user=request.user, evaluations__priority_category=eval_filters["priority"])
        if eval_filters["status"]:
            qs = qs.filter(evaluations__user=request.user, evaluations__status=eval_filters["status"])
        if eval_filters["min_score"] is not None:
            qs = qs.filter(evaluations__user=request.user, evaluations__suitability_score__gte=eval_filters["min_score"])
        if eval_filters["max_score"] is not None:
            qs = qs.filter(evaluations__user=request.user, evaluations__suitability_score__lte=eval_filters["max_score"])
        if any(eval_filters.values()) or eval_filters["min_score"] is not None or eval_filters["max_score"] is not None:
            qs = qs.distinct()

        base_state = compute_user_evaluation_base_state(request.user)
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request, view=self)
        serialized = CanonicalJobListSerializer(page, many=True, context={"eval_base_state": base_state}).data
        return paginator.get_paginated_response(serialized)


class CanonicalJobDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(
            CanonicalJob.objects.select_related("analysis").prefetch_related(
                "source_listings",
                "evaluations",
                "application_preparations",
                "application_preparations__selected_resume",
            ),
            pk=job_id,
            user=request.user,
        )
        base_state = compute_user_evaluation_base_state(request.user)
        return Response(CanonicalJobDetailSerializer(job, context={"eval_base_state": base_state}).data)


class CanonicalJobSourcesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(CanonicalJob.objects.prefetch_related("source_listings"), pk=job_id, user=request.user)
        return Response(
            {
                "job_id": str(job.id),
                "primary_source": job.primary_source,
                "canonical_url": job.canonical_url,
                "application_destination": {
                    "application_url": job.application_url,
                    "destination_type": job.destination_type,
                    "destination_source": job.destination_source,
                    "destination_connector": job.destination_connector,
                    "redirect_chain": job.redirect_chain,
                    "destination_verified_at": job.destination_verified_at,
                },
                "source_listings": JobSourceListingSerializer(job.source_listings.all(), many=True).data,
            }
        )


class CanonicalJobRefreshView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, job_id):
        job = get_object_or_404(CanonicalJob.objects.prefetch_related("source_listings"), pk=job_id, user=request.user)
        try:
            connector = get_connector(job.primary_source)
            if not connector.capabilities.supports_refresh:
                raise UnsupportedConnectorError(f"Refreshing listings from '{connector.name}' is not supported.")
            schedule = get_or_create_schedule(request.user)
            action, updated = refresh_single_job(
                job,
                run_ai=schedule.run_ai_analysis,
                enqueue_fn=enqueue_job_analysis,
            )
        except UnsupportedConnectorError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except SessionExpiredError as exc:
            return Response({"detail": str(exc), "code": exc.code}, status=status.HTTP_409_CONFLICT)
        except ConnectorError as exc:
            code_status = status.HTTP_503_SERVICE_UNAVAILABLE if exc.retryable else status.HTTP_400_BAD_REQUEST
            return Response({"detail": str(exc), "code": exc.code}, status=code_status)

        refreshed = (
            CanonicalJob.objects.select_related("analysis")
            .prefetch_related(
                "source_listings",
                "evaluations",
                "application_preparations",
                "application_preparations__selected_resume",
            )
            .get(pk=updated.pk)
        )
        base_state = compute_user_evaluation_base_state(request.user)
        return Response({"refresh_action": action, "job": CanonicalJobDetailSerializer(refreshed, context={"eval_base_state": base_state}).data})


class JobEvaluateView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, job_id):
        job = get_object_or_404(CanonicalJob.objects.select_related("analysis"), pk=job_id, user=request.user)
        serializer = JobEvaluationRequestSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        refresh = serializer.validated_data.get("refresh", False)

        evaluation, should_enqueue = request_job_evaluation(user=request.user, job=job, refresh=refresh)
        if should_enqueue:
            enqueue_job_evaluation(str(evaluation.id), force=refresh)
            evaluation.refresh_from_db()
        base_state = compute_user_evaluation_base_state(request.user)
        payload = JobEvaluationDetailSerializer(evaluation, context={"eval_base_state": base_state}).data
        payload["reused"] = not should_enqueue and evaluation.status == JobEvaluation.STATUS_COMPLETED
        http_status = (
            status.HTTP_202_ACCEPTED
            if should_enqueue or evaluation.status in {JobEvaluation.STATUS_PENDING, JobEvaluation.STATUS_PROCESSING}
            else status.HTTP_200_OK
        )
        return Response(payload, status=http_status)


class JobEvaluationDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        evaluation = get_object_or_404(
            JobEvaluation.objects.select_related("canonical_job", "canonical_job__analysis"),
            user=request.user,
            canonical_job=job,
        )
        base_state = compute_user_evaluation_base_state(request.user)
        return Response(JobEvaluationDetailSerializer(evaluation, context={"eval_base_state": base_state}).data)


class JobEvaluationRetryView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, job_id):
        job = get_object_or_404(CanonicalJob, pk=job_id, user=request.user)
        stale_cutoff = timezone.now() - timedelta(seconds=STALE_EVAL_TASK_SECONDS)
        with transaction.atomic():
            evaluation = get_object_or_404(
                JobEvaluation.objects.select_for_update(),
                user=request.user,
                canonical_job=job,
            )
            is_active = (
                evaluation.status in {JobEvaluation.STATUS_PENDING, JobEvaluation.STATUS_PROCESSING}
                and evaluation.updated_at >= stale_cutoff
            )
            if is_active:
                base_state = compute_user_evaluation_base_state(request.user)
                return Response(
                    JobEvaluationDetailSerializer(evaluation, context={"eval_base_state": base_state}).data,
                    status=status.HTTP_202_ACCEPTED,
                )
            evaluation.status = JobEvaluation.STATUS_PENDING
            evaluation.error_message = ""
            evaluation.save(update_fields=["status", "error_message", "updated_at"])
            enqueue_job_evaluation(str(evaluation.id), force=True)
        evaluation.refresh_from_db()

        base_state = compute_user_evaluation_base_state(request.user)
        return Response(
            JobEvaluationDetailSerializer(evaluation, context={"eval_base_state": base_state}).data,
            status=status.HTTP_202_ACCEPTED,
        )


class JobEvaluationListView(APIView):
    permission_classes = [IsAuthenticated]
    pagination_class = DiscoveredJobPagination

    def get(self, request):
        params = request.query_params
        eval_filters = _parse_evaluation_filters(params, status_param="status")
        qs = JobEvaluation.objects.filter(user=request.user).select_related("canonical_job", "canonical_job__analysis")

        q = (params.get("q") or "").strip()
        if q:
            qs = qs.filter(Q(canonical_job__title__icontains=q) | Q(canonical_job__company_name__icontains=q))
        if eval_filters["eligibility"]:
            qs = qs.filter(eligibility_status=eval_filters["eligibility"])
        if eval_filters["priority"]:
            qs = qs.filter(priority_category=eval_filters["priority"])
        if eval_filters["status"]:
            qs = qs.filter(status=eval_filters["status"])
        if eval_filters["min_score"] is not None:
            qs = qs.filter(suitability_score__gte=eval_filters["min_score"])
        if eval_filters["max_score"] is not None:
            qs = qs.filter(suitability_score__lte=eval_filters["max_score"])

        base_state = compute_user_evaluation_base_state(request.user)
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(qs, request, view=self)
        serialized = JobEvaluationListSerializer(page, many=True, context={"eval_base_state": base_state}).data
        return paginator.get_paginated_response(serialized)
