import uuid

from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.resumes.models import Resume

from .catalog import PORTAL_MAP
from .models import PortalConnection, PortalResumeState
from .resume_state import (
    compare_portal_resume_with_recommendation,
    confirm_portal_resume_state,
    inspect_portal_resume_state,
    provenance_label_for_state,
)
from .serializers import reject_forbidden_secret_keys


class PortalResumeStateSerializer(serializers.ModelSerializer):
    portal = serializers.CharField(source="connection.portal", read_only=True)
    portal_label = serializers.SerializerMethodField()
    connection_status = serializers.CharField(source="connection.status", read_only=True)
    matched_library_resume_id = serializers.UUIDField(read_only=True)
    matched_library_resume_title = serializers.SerializerMethodField()
    provenance_label = serializers.SerializerMethodField()

    class Meta:
        model = PortalResumeState
        fields = (
            "id",
            "connection_id",
            "portal",
            "portal_label",
            "connection_status",
            "status",
            "source_method",
            "provenance_label",
            "detected_resume_name",
            "detected_resume_version",
            "matched_library_resume_id",
            "matched_library_resume_title",
            "user_confirmed",
            "user_confirmed_at",
            "comparison_notes",
            "last_inspected_at",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields

    def get_portal_label(self, obj: PortalResumeState) -> str:
        return PORTAL_MAP.get(obj.connection.portal, {}).get("name", obj.connection.portal.title())

    def get_matched_library_resume_title(self, obj: PortalResumeState) -> str | None:
        return obj.matched_library_resume.title if obj.matched_library_resume else None

    def get_provenance_label(self, obj: PortalResumeState) -> str:
        return provenance_label_for_state(obj.source_method)


class PortalResumeStateConfirmSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=[
            PortalResumeState.STATUS_KNOWN,
            PortalResumeState.STATUS_UNKNOWN,
            PortalResumeState.STATUS_NOT_APPLICABLE,
            PortalResumeState.STATUS_REQUIRES_USER_ACTION,
        ],
        required=False,
    )
    matched_library_resume_id = serializers.UUIDField(required=False, allow_null=True)
    detected_resume_name = serializers.CharField(required=False, allow_blank=True, max_length=255)
    detected_resume_version = serializers.CharField(required=False, allow_blank=True, max_length=120)
    notes = serializers.CharField(required=False, allow_blank=True, max_length=1000)
    clear_confirmation = serializers.BooleanField(required=False, default=False)

    def validate_matched_library_resume_id(self, value):
        if value is None:
            return None
        request = self.context.get("request")
        resume = Resume.objects.filter(pk=value, user=request.user).first()
        if resume is None:
            raise serializers.ValidationError("Selected resume does not exist in your Resume Library.")
        return resume

    def validate(self, attrs):
        reject_forbidden_secret_keys(self.initial_data)
        if not attrs.get("clear_confirmation"):
            has_resume = bool(
                attrs.get("matched_library_resume_id")
                or (attrs.get("detected_resume_name") or "").strip()
            )
            chosen_status = attrs.get("status")
            if chosen_status == PortalResumeState.STATUS_KNOWN and not has_resume:
                raise serializers.ValidationError(
                    "Provide either a library resume or the detected resume name when marking state as known."
                )
            if not has_resume and chosen_status not in {
                PortalResumeState.STATUS_NOT_APPLICABLE,
                PortalResumeState.STATUS_UNKNOWN,
                PortalResumeState.STATUS_REQUIRES_USER_ACTION,
            }:
                raise serializers.ValidationError(
                    "Confirm which resume is uploaded on the portal or mark its state explicitly."
                )
        return attrs


class PortalResumeStateView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, portal_id):
        connection = get_object_or_404(PortalConnection, pk=portal_id, user=request.user)
        state = inspect_portal_resume_state(connection)

        recommended_resume = None
        recommended_resume_id = request.query_params.get("recommended_resume_id")
        if recommended_resume_id:
            try:
                parsed_id = uuid.UUID(str(recommended_resume_id).strip())
            except ValueError as exc:
                raise ValidationError({"recommended_resume_id": "Invalid resume UUID."}) from exc
            recommended_resume = get_object_or_404(Resume, pk=parsed_id, user=request.user)

        comparison = compare_portal_resume_with_recommendation(connection, recommended_resume)
        payload = PortalResumeStateSerializer(state).data
        payload["comparison"] = comparison
        return Response(payload)


class PortalResumeStateConfirmView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, portal_id):
        connection = get_object_or_404(PortalConnection, pk=portal_id, user=request.user)
        serializer = PortalResumeStateConfirmSerializer(
            data=request.data,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        state = confirm_portal_resume_state(
            connection,
            status=data.get("status"),
            matched_library_resume=data.get("matched_library_resume_id"),
            detected_resume_name=data.get("detected_resume_name", ""),
            detected_resume_version=data.get("detected_resume_version", ""),
            notes=data.get("notes", ""),
            clear_confirmation=data.get("clear_confirmation", False),
        )
        payload = PortalResumeStateSerializer(state).data
        payload["comparison"] = compare_portal_resume_with_recommendation(connection, None)
        return Response(payload, status=status.HTTP_200_OK)
