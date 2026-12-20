from rest_framework import serializers

from config.security import UnsafeURLError, validate_public_https_url_syntax

from .catalog import PORTAL_MAP
from .models import PortalConnection
from .services import reject_forbidden_secret_keys


class PortalConnectionSerializer(serializers.ModelSerializer):
    portal_name = serializers.SerializerMethodField()
    health = serializers.CharField(read_only=True)
    has_session = serializers.SerializerMethodField()
    preferred_resume_title = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()
    integration_status = serializers.SerializerMethodField()
    auth_method = serializers.SerializerMethodField()

    class Meta:
        model = PortalConnection
        fields = (
            "id",
            "portal",
            "portal_name",
            "custom_label",
            "portal_url",
            "status",
            "health",
            "status_message",
            "has_session",
            "session_expires_at",
            "last_checked_at",
            "last_verified_at",
            "preferred_resume",
            "preferred_resume_title",
            "resume_handling_mode",
            "integration_status",
            "auth_method",
            "capabilities",
            "created_at",
            "updated_at",
        )
        read_only_fields = (
            "id",
            "portal",
            "portal_name",
            "status",
            "health",
            "status_message",
            "has_session",
            "session_expires_at",
            "last_checked_at",
            "last_verified_at",
            "preferred_resume_title",
            "integration_status",
            "auth_method",
            "capabilities",
            "created_at",
            "updated_at",
        )

    def get_portal_name(self, obj: PortalConnection) -> str:
        return PORTAL_MAP[obj.portal]["name"]

    def get_has_session(self, obj: PortalConnection) -> bool:
        return bool(obj.encrypted_session_data)

    def get_preferred_resume_title(self, obj: PortalConnection) -> str | None:
        return obj.preferred_resume.title if obj.preferred_resume else None

    def get_capabilities(self, obj: PortalConnection) -> dict:
        return PORTAL_MAP[obj.portal]["capabilities"]

    def get_integration_status(self, obj: PortalConnection) -> str:
        return PORTAL_MAP[obj.portal]["integration_status"]

    def get_auth_method(self, obj: PortalConnection) -> str:
        return PORTAL_MAP[obj.portal]["auth_method"]


class PortalConnectionWriteSerializer(serializers.ModelSerializer):
    portal = serializers.ChoiceField(choices=list(PORTAL_MAP.keys()), required=False)

    class Meta:
        model = PortalConnection
        fields = (
            "portal",
            "custom_label",
            "portal_url",
            "preferred_resume",
            "resume_handling_mode",
        )

    def validate_custom_label(self, value: str) -> str:
        return " ".join(value.split()).strip()

    def validate_portal_url(self, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ""
        try:
            return validate_public_https_url_syntax(cleaned)[0]
        except UnsafeURLError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_preferred_resume(self, resume):
        if resume is None:
            return None
        request = self.context.get("request")
        if request is not None and resume.user_id != request.user.id:
            raise serializers.ValidationError("Selected resume does not belong to the current user.")
        return resume

    def validate(self, attrs):
        reject_forbidden_secret_keys(self.initial_data)

        portal_key = attrs.get("portal") or (self.instance.portal if self.instance is not None else None)
        if not portal_key:
            raise serializers.ValidationError({"portal": "Portal selection is required."})

        if self.instance is None:
            request = self.context.get("request")
            if request is not None and PortalConnection.objects.filter(user=request.user, portal=portal_key).exists():
                raise serializers.ValidationError({"portal": "A connection record already exists for this portal."})
        elif "portal" in attrs and attrs["portal"] != self.instance.portal:
            raise serializers.ValidationError({"portal": "Portal type cannot be changed after creation."})

        if attrs.get("portal_url") and not PORTAL_MAP[portal_key]["supports_custom_url"]:
            raise serializers.ValidationError({"portal_url": "Custom URLs are only supported for Company Career Portals."})

        return attrs


class PortalSessionUploadSerializer(serializers.Serializer):
    cookies = serializers.ListField(allow_empty=False, max_length=200)
    origins = serializers.ListField(required=False, default=list)

    def validate(self, attrs):
        reject_forbidden_secret_keys(self.initial_data)
        return attrs
