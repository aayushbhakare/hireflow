from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .batch import (
    BatchError,
    _batch_has_protected_state,
    apply_remaining_jobs,
    build_batch_report,
    cancel_batch,
    cleanup_expired_batches,
    create_batch,
    get_daily_quota_status,
    get_or_create_batch_rule,
    recover_stale_batches,
)
from .batch_serializers import (
    ApplicationBatchProgressSerializer,
    BatchAutomationRuleSerializer,
    BatchCreateSerializer,
    Stage2ApplyAllSerializer,
    Stage2ApplySelectedSerializer,
)
from .models import ApplicationBatch
from .tasks import enqueue_batch_item_execution, enqueue_batch_pipeline


def _get_current_temporary_batch(user) -> ApplicationBatch | None:
    """Return only the active or current non-expired temporary batch (never an archive of history)."""
    now = timezone.now()
    cleanup_expired_batches(user=user)
    return (
        ApplicationBatch.objects.select_related("discovery_run")
        .filter(user=user)
        .filter(
            Q(status__in=ApplicationBatch.ACTIVE_STATUSES | {ApplicationBatch.STATUS_STAGE_2_READY})
            | Q(expires_at__isnull=True)
            | Q(expires_at__gt=now)
        )
        .order_by("-created_at")
        .first()
    )


def _batch_payload(batch: ApplicationBatch) -> dict:
    return {
        "batch": ApplicationBatchProgressSerializer(batch).data,
        "report": build_batch_report(batch),
    }


def _batch_error_response(exc: BatchError) -> Response:
    payload: dict = {"detail": str(exc), "code": exc.code}
    if exc.details:
        payload["details"] = exc.details
    return Response(payload, status=exc.http_status)


class BatchRulesView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        rule = get_or_create_batch_rule(request.user)
        return Response(
            {
                "rules": BatchAutomationRuleSerializer(rule).data,
                "daily_quota": get_daily_quota_status(request.user, rule=rule),
            }
        )

    def patch(self, request):
        rule = get_or_create_batch_rule(request.user)
        serializer = BatchAutomationRuleSerializer(rule, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        saved = serializer.save()

        now = timezone.now()
        if saved.schedule_enabled:
            if (
                saved.next_batch_at is None
                or "schedule_enabled" in serializer.validated_data
                or "schedule_interval_minutes" in serializer.validated_data
            ):
                saved.next_batch_at = now + timedelta(minutes=saved.schedule_interval_minutes)
                saved.save(update_fields=["next_batch_at", "updated_at"])
        elif saved.next_batch_at is not None:
            saved.next_batch_at = None
            saved.save(update_fields=["next_batch_at", "updated_at"])

        return Response(
            {
                "rules": BatchAutomationRuleSerializer(saved).data,
                "daily_quota": get_daily_quota_status(request.user, rule=saved),
            }
        )


def _current_batch_response(user, *, include_rules: bool) -> Response:
    rule = get_or_create_batch_rule(user)
    batch = _get_current_temporary_batch(user)
    payload: dict = {
        "current_batch": ApplicationBatchProgressSerializer(batch).data if batch else None,
        "report": build_batch_report(batch) if batch else None,
        "daily_quota": get_daily_quota_status(user, rule=rule),
    }
    if include_rules:
        payload["rules"] = BatchAutomationRuleSerializer(rule).data
    return Response(payload)


def _handle_stage_2_decision(
    request,
    batch_id,
    *,
    decision: str,
    serializer_cls=None,
    success_status: int = status.HTTP_202_ACCEPTED,
) -> Response:
    batch = get_object_or_404(ApplicationBatch, pk=batch_id, user=request.user)
    kwargs: dict = {"decision": decision}
    if serializer_cls is not None:
        serializer = serializer_cls(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        kwargs.update(
            {
                "confirm_execution": data["confirm_execution"],
                "expected_hashes": data["expected_hashes"],
                "async_dispatch_fn": enqueue_batch_item_execution,
            }
        )
        if "item_ids" in data:
            kwargs["item_ids"] = data["item_ids"]
    try:
        result = apply_remaining_jobs(batch, **kwargs)
    except BatchError as exc:
        return _batch_error_response(exc)
    batch.refresh_from_db()
    return Response({"action": result, **_batch_payload(batch)}, status=success_status)


class BatchCurrentCreateView(APIView):
    """Retrieve current temporary operational batch state or create/start a new Stage 1 batch run."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        return _current_batch_response(request.user, include_rules=True)

    def post(self, request):
        serializer = BatchCreateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            batch = create_batch(
                request.user,
                sources=data.get("sources"),
                trigger_type=ApplicationBatch.TRIGGER_MANUAL,
                auto_authorize_stage_1=data.get("auto_authorize_stage_1", False),
            )
        except BatchError as exc:
            return _batch_error_response(exc)

        enqueue_batch_pipeline(str(batch.id))
        batch.refresh_from_db()
        return Response(_batch_payload(batch), status=status.HTTP_202_ACCEPTED)


class BatchCurrentDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return _current_batch_response(request.user, include_rules=False)


class BatchDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, batch_id):
        recover_stale_batches(user=request.user)
        batch = get_object_or_404(
            ApplicationBatch.objects.select_related("discovery_run"),
            pk=batch_id,
            user=request.user,
        )
        return Response(_batch_payload(batch))

    def delete(self, request, batch_id):
        recover_stale_batches(user=request.user)
        with transaction.atomic():
            batch = get_object_or_404(
                ApplicationBatch.objects.select_for_update(of=("self",)),
                pk=batch_id,
                user=request.user,
            )
            if batch.status in ApplicationBatch.ACTIVE_STATUSES:
                return Response(
                    {"detail": "Cannot clear an active batch while it is running. Cancel first.", "code": "batch_active"},
                    status=status.HTTP_409_CONFLICT,
                )
            if _batch_has_protected_state(batch):
                return Response(
                    {
                        "detail": "Cannot delete temporary batch while queued, executing, or unresolved uncertain submissions exist.",
                        "code": "protected_batch_state",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            batch.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class BatchReportView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, batch_id):
        recover_stale_batches(user=request.user)
        batch = get_object_or_404(
            ApplicationBatch.objects.select_related("discovery_run"),
            pk=batch_id,
            user=request.user,
        )
        return Response(build_batch_report(batch))


class BatchRemainingListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, batch_id):
        recover_stale_batches(user=request.user)
        batch = get_object_or_404(
            ApplicationBatch.objects.select_related("discovery_run"),
            pk=batch_id,
            user=request.user,
        )
        report = build_batch_report(batch)
        return Response(
            {
                "batch_id": report["batch_id"],
                "status": report["status"],
                "remaining_eligible_count": report["remaining_eligible_count"],
                "remaining_eligible_jobs": report["remaining_eligible_jobs"],
                "pending_approval_jobs": report["pending_approval_jobs"],
                "daily_quota": report["daily_quota"],
            }
        )


class BatchApplyAllView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, batch_id):
        return _handle_stage_2_decision(
            request,
            batch_id,
            decision=ApplicationBatch.DECISION_APPLY_ALL,
            serializer_cls=Stage2ApplyAllSerializer,
            success_status=status.HTTP_202_ACCEPTED,
        )


class BatchApplySelectedView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, batch_id):
        return _handle_stage_2_decision(
            request,
            batch_id,
            decision=ApplicationBatch.DECISION_APPLY_SELECTED,
            serializer_cls=Stage2ApplySelectedSerializer,
            success_status=status.HTTP_202_ACCEPTED,
        )


class BatchSkipRemainingView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, batch_id):
        return _handle_stage_2_decision(
            request,
            batch_id,
            decision=ApplicationBatch.DECISION_SKIP,
            serializer_cls=None,
            success_status=status.HTTP_200_OK,
        )


class BatchCancelView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, batch_id):
        batch = get_object_or_404(ApplicationBatch, pk=batch_id, user=request.user)
        updated = cancel_batch(batch)
        http_status = (
            status.HTTP_202_ACCEPTED
            if updated.status in ApplicationBatch.ACTIVE_STATUSES
            else status.HTTP_200_OK
        )
        return Response(_batch_payload(updated), status=http_status)
