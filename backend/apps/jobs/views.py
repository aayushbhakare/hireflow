from datetime import timedelta

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .analyzer import STALE_JOB_TASK_SECONDS, request_job_analysis
from .models import JobDescriptionAnalysis
from .serializers import (
    JobDescriptionDetailSerializer,
    JobDescriptionListSerializer,
    JobDescriptionSubmitSerializer,
)
from .tasks import enqueue_job_analysis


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

        return Response(JobDescriptionDetailSerializer(analysis).data, status=status.HTTP_202_ACCEPTED)
