from datetime import timedelta
import logging
import re

from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .intelligence import MIN_RESUME_ANALYSIS_CHARS
from .models import Resume, ResumeExtraction, ResumeIntelligence
from .profile_sync import confirm_resume_to_profile
from .serializers import (
    ResumeAnalysisStartSerializer,
    ResumeConfirmProfileSerializer,
    ResumeDetailSerializer,
    ResumeExtractionSerializer,
    ResumeExtractionUpdateSerializer,
    ResumeIntelligenceSerializer,
    ResumeListSerializer,
    ResumeRenameSerializer,
    ResumeUploadSerializer,
)
from .storage import ResumeStorageError, build_storage_key, get_resume_storage
from .tasks import STALE_TASK_SECONDS, enqueue_resume_analysis, enqueue_resume_processing
from .validators import ALLOWED_MIME_TYPES

logger = logging.getLogger(__name__)
User = get_user_model()


def _get_user_resume(user, resume_id):
    return get_object_or_404(Resume.objects.select_related("extraction", "intelligence"), pk=resume_id, user=user)


def _get_user_extraction(user, resume_id):
    resume = _get_user_resume(user, resume_id)
    extraction = getattr(resume, "extraction", None)
    if extraction is None:
        raise Http404("Resume has not been parsed yet.")
    return extraction


class ResumeListCreateView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        resumes = Resume.objects.filter(user=request.user).select_related("extraction", "intelligence")
        return Response(ResumeListSerializer(resumes, many=True).data)

    def post(self, request):
        serializer = ResumeUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        data = serializer.validated_data
        file_format = data["file_format"]
        content_type = next(iter(ALLOWED_MIME_TYPES[file_format]))
        storage = get_resume_storage()
        storage_key = build_storage_key(request.user.id, file_format)

        try:
            storage.save(storage_key, data["file_bytes"], content_type)
        except ResumeStorageError:
            logger.exception("Failed to store uploaded resume for user_id=%s", request.user.id)
            return Response(
                {"detail": "Unable to store uploaded file right now."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        try:
            with transaction.atomic():
                if data["is_preferred"]:
                    User.objects.select_for_update().get(pk=request.user.pk)
                    Resume.objects.filter(user=request.user, is_preferred=True).update(is_preferred=False)
                resume = Resume.objects.create(
                    user=request.user,
                    title=data["title"],
                    original_filename=data["sanitized_filename"],
                    file_format=file_format,
                    file_size=len(data["file_bytes"]),
                    storage_backend=storage.backend_name,
                    storage_key=storage_key,
                    processing_status=Resume.STATUS_PENDING,
                    is_preferred=data["is_preferred"],
                )
                enqueue_resume_processing(str(resume.id))
            resume.refresh_from_db()
        except Exception:
            try:
                storage.delete(storage_key)
            except ResumeStorageError:
                logger.warning("Failed to clean up orphaned storage object for key=%s", storage_key)
            raise

        return Response(ResumeListSerializer(resume).data, status=status.HTTP_201_CREATED)


class ResumeDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, resume_id):
        resume = _get_user_resume(request.user, resume_id)
        return Response(ResumeDetailSerializer(resume).data)

    def patch(self, request, resume_id):
        resume = _get_user_resume(request.user, resume_id)
        serializer = ResumeRenameSerializer(resume, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(ResumeListSerializer(resume).data)

    def delete(self, request, resume_id):
        resume = _get_user_resume(request.user, resume_id)
        backend_name = resume.storage_backend
        storage_key = resume.storage_key

        def _cleanup_storage():
            try:
                get_resume_storage(backend_name).delete(storage_key)
            except ResumeStorageError:
                logger.warning("Failed to delete stored file for resume_id=%s", resume_id)

        with transaction.atomic():
            resume.delete()
            transaction.on_commit(_cleanup_storage)

        return Response(status=status.HTTP_204_NO_CONTENT)


class ResumeDownloadView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, resume_id):
        resume = _get_user_resume(request.user, resume_id)
        try:
            content = get_resume_storage(resume.storage_backend).read(resume.storage_key)
        except ResumeStorageError:
            logger.warning("Download read failed for resume_id=%s", resume_id)
            return Response(
                {"detail": "Stored resume file is unavailable."},
                status=status.HTTP_404_NOT_FOUND,
            )

        content_type = next(iter(ALLOWED_MIME_TYPES[resume.file_format]))
        response = HttpResponse(content, content_type=content_type)
        safe_download_name = re.sub(r'[\r\n"]', "", resume.original_filename or "").strip() or "resume"
        response["Content-Disposition"] = f'attachment; filename="{safe_download_name}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


class ResumeExtractionView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, resume_id):
        extraction = _get_user_extraction(request.user, resume_id)
        return Response(ResumeExtractionSerializer(extraction).data)

    def patch(self, request, resume_id):
        serializer = ResumeExtractionUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            extraction = get_object_or_404(
                ResumeExtraction.objects.select_for_update(of=("self",)).select_related("resume"),
                resume_id=resume_id,
                resume__user=request.user,
            )
            merged = dict(extraction.reviewed_data or {})
            for key, val in serializer.validated_data["reviewed_data"].items():
                if key == "personal":
                    existing_personal = dict(merged.get("personal") or {})
                    existing_personal.update(val)
                    merged["personal"] = existing_personal
                else:
                    merged[key] = val

            extraction.reviewed_data = merged
            extraction.is_user_reviewed = True
            extraction.save(update_fields=["reviewed_data", "is_user_reviewed", "updated_at"])

        return Response(ResumeExtractionSerializer(extraction).data)


class ResumeConfirmProfileView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, resume_id):
        extraction = _get_user_extraction(request.user, resume_id)

        serializer = ResumeConfirmProfileSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        result = confirm_resume_to_profile(
            request.user,
            extraction,
            personal_fields=serializer.validated_data["personal_fields"],
            sections=serializer.validated_data["sections"],
            overwrite_existing=serializer.validated_data["overwrite_existing"],
        )
        return Response(result)


class ResumeRetryView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, resume_id):
        stale_cutoff = timezone.now() - timedelta(seconds=STALE_TASK_SECONDS)
        with transaction.atomic():
            resume = get_object_or_404(Resume.objects.select_for_update(), pk=resume_id, user=request.user)
            is_stuck = resume.processing_status in {Resume.STATUS_PENDING, Resume.STATUS_PROCESSING} and resume.updated_at < stale_cutoff
            if resume.processing_status not in {Resume.STATUS_FAILED, Resume.STATUS_UPLOADED} and not is_stuck:
                return Response(
                    {"detail": "Only failed, unqueued, or timed-out resumes can be reprocessed."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            resume.processing_status = Resume.STATUS_PENDING
            resume.processing_error = ""
            resume.save(update_fields=["processing_status", "processing_error", "updated_at"])
            enqueue_resume_processing(str(resume.id))
        resume.refresh_from_db()

        return Response(ResumeListSerializer(resume).data, status=status.HTTP_202_ACCEPTED)


class ResumeSetPreferredView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, resume_id):
        with transaction.atomic():
            User.objects.select_for_update().get(pk=request.user.pk)
            resume = get_object_or_404(Resume.objects.select_for_update(), pk=resume_id, user=request.user)
            Resume.objects.filter(user=request.user, is_preferred=True).exclude(pk=resume.pk).update(is_preferred=False)
            if not resume.is_preferred:
                resume.is_preferred = True
                resume.save(update_fields=["is_preferred", "updated_at"])

        return Response(ResumeListSerializer(resume).data)


class ResumeAnalysisView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, resume_id):
        resume = _get_user_resume(request.user, resume_id)
        intelligence = getattr(resume, "intelligence", None)
        if intelligence is None:
            return Response(
                {"detail": "Resume intelligence analysis has not been run yet."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(ResumeIntelligenceSerializer(intelligence).data)

    def post(self, request, resume_id):
        serializer = ResumeAnalysisStartSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        refresh = serializer.validated_data["refresh"]

        with transaction.atomic():
            resume = get_object_or_404(
                Resume.objects.select_for_update(of=("self",)).select_related("extraction"),
                pk=resume_id,
                user=request.user,
            )
            if resume.processing_status != Resume.STATUS_COMPLETED:
                return Response(
                    {"detail": "Resume text extraction must complete before AI analysis can run."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            extraction = getattr(resume, "extraction", None)
            raw_text = (extraction.raw_text or "").strip() if extraction else ""
            if len(raw_text) < MIN_RESUME_ANALYSIS_CHARS:
                return Response(
                    {"detail": "Extracted resume text is empty or too short for AI analysis."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            intelligence = ResumeIntelligence.objects.select_for_update().filter(resume=resume).first()
            stale_cutoff = timezone.now() - timedelta(seconds=STALE_TASK_SECONDS)
            if intelligence is not None:
                is_active = (
                    intelligence.status in {ResumeIntelligence.STATUS_PENDING, ResumeIntelligence.STATUS_PROCESSING}
                    and intelligence.updated_at >= stale_cutoff
                )
                if is_active:
                    return Response(ResumeIntelligenceSerializer(intelligence).data, status=status.HTTP_202_ACCEPTED)
                if (
                    intelligence.status == ResumeIntelligence.STATUS_COMPLETED
                    and not refresh
                    and not intelligence.is_stale
                ):
                    return Response(ResumeIntelligenceSerializer(intelligence).data, status=status.HTTP_200_OK)

                intelligence.status = ResumeIntelligence.STATUS_PENDING
                intelligence.error_message = ""
                intelligence.save(update_fields=["status", "error_message", "updated_at"])
                force_run = True
            else:
                intelligence = ResumeIntelligence.objects.create(
                    resume=resume,
                    status=ResumeIntelligence.STATUS_PENDING,
                )
                force_run = False

            enqueue_resume_analysis(str(intelligence.id), force=force_run)
        intelligence.refresh_from_db()

        return Response(ResumeIntelligenceSerializer(intelligence).data, status=status.HTTP_202_ACCEPTED)
