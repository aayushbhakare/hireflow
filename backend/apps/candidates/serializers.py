import re

from rest_framework import serializers

from .models import (
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Internship,
    Language,
    Project,
    Skill,
)

PHONE_RE = re.compile(r"^\+?[0-9\s\-().]{7,20}$")
AUDIT_FIELDS = ("id", "source", "is_verified", "created_at", "updated_at")


def validate_date_range(
    attrs,
    instance,
    *,
    start_field: str = "start_date",
    end_field: str = "end_date",
    current_field: str = "is_current",
):
    start = attrs.get(start_field, getattr(instance, start_field, None))
    end = attrs.get(end_field, getattr(instance, end_field, None))
    is_current = attrs.get(current_field, getattr(instance, current_field, False))

    if is_current and end is not None:
        raise serializers.ValidationError({end_field: f"Must be empty when {current_field} is true."})
    if start is not None and end is not None and end < start:
        raise serializers.ValidationError({end_field: f"{end_field} cannot be earlier than {start_field}."})


def validate_unique_profile_name(serializer, model, value: str, label: str) -> str:
    name = value.strip()
    if not name:
        raise serializers.ValidationError(f"{label} name cannot be blank.")
    request = serializer.context.get("request")
    if request and hasattr(request.user, "candidate_profile"):
        qs = model.objects.filter(profile=request.user.candidate_profile, name__iexact=name)
        if serializer.instance is not None:
            qs = qs.exclude(pk=serializer.instance.pk)
        if qs.exists():
            raise serializers.ValidationError(f"This {label.lower()} is already listed on your profile.")
    return name


class EducationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Education
        fields = (
            "id",
            "institution",
            "degree",
            "field_of_study",
            "start_date",
            "end_date",
            "is_current",
            "grade",
            "description",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = AUDIT_FIELDS

    def validate(self, attrs):
        validate_date_range(attrs, self.instance)
        return attrs


class SkillSerializer(serializers.ModelSerializer):
    class Meta:
        model = Skill
        fields = (
            "id",
            "name",
            "category",
            "proficiency",
            "years_of_experience",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = AUDIT_FIELDS

    def validate_name(self, value: str) -> str:
        return validate_unique_profile_name(self, Skill, value, "Skill")

    def validate_years_of_experience(self, value):
        if value is not None and (value < 0 or value > 60):
            raise serializers.ValidationError("Years of experience must be between 0 and 60.")
        return value


class ExperienceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Experience
        fields = (
            "id",
            "company_name",
            "role_title",
            "location",
            "work_mode",
            "start_date",
            "end_date",
            "is_current",
            "description",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = AUDIT_FIELDS

    def validate(self, attrs):
        validate_date_range(attrs, self.instance)
        return attrs


class InternshipSerializer(serializers.ModelSerializer):
    class Meta:
        model = Internship
        fields = ExperienceSerializer.Meta.fields
        read_only_fields = AUDIT_FIELDS

    def validate(self, attrs):
        validate_date_range(attrs, self.instance)
        return attrs


class ProjectSerializer(serializers.ModelSerializer):
    tech_stack = serializers.ListField(
        child=serializers.CharField(max_length=60),
        required=False,
        default=list,
        max_length=30,
    )

    class Meta:
        model = Project
        fields = (
            "id",
            "title",
            "role",
            "description",
            "tech_stack",
            "project_url",
            "repo_url",
            "start_date",
            "end_date",
            "is_ongoing",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = AUDIT_FIELDS

    def validate_tech_stack(self, value: list[str]) -> list[str]:
        return [item.strip() for item in value if item.strip()]

    def validate(self, attrs):
        validate_date_range(attrs, self.instance, current_field="is_ongoing")
        return attrs


class CertificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Certification
        fields = (
            "id",
            "name",
            "issuing_organization",
            "issue_date",
            "expiration_date",
            "does_not_expire",
            "credential_id",
            "credential_url",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = AUDIT_FIELDS

    def validate(self, attrs):
        validate_date_range(
            attrs,
            self.instance,
            start_field="issue_date",
            end_field="expiration_date",
            current_field="does_not_expire",
        )
        return attrs


class LanguageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Language
        fields = (
            "id",
            "name",
            "proficiency",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
        )
        read_only_fields = AUDIT_FIELDS

    def validate_name(self, value: str) -> str:
        return validate_unique_profile_name(self, Language, value, "Language")


class CandidateProfileSerializer(serializers.ModelSerializer):
    email = serializers.EmailField(source="user.email", read_only=True)
    educations = EducationSerializer(many=True, read_only=True)
    skills = SkillSerializer(many=True, read_only=True)
    experiences = ExperienceSerializer(many=True, read_only=True)
    internships = InternshipSerializer(many=True, read_only=True)
    projects = ProjectSerializer(many=True, read_only=True)
    certifications = CertificationSerializer(many=True, read_only=True)
    languages = LanguageSerializer(many=True, read_only=True)

    class Meta:
        model = CandidateProfile
        fields = (
            "id",
            "email",
            "full_name",
            "headline",
            "summary",
            "phone",
            "contact_email",
            "city",
            "state",
            "country",
            "linkedin_url",
            "github_url",
            "portfolio_url",
            "other_url",
            "source",
            "is_verified",
            "created_at",
            "updated_at",
            "educations",
            "skills",
            "experiences",
            "internships",
            "projects",
            "certifications",
            "languages",
        )
        read_only_fields = AUDIT_FIELDS

    def validate_full_name(self, value: str) -> str:
        name = value.strip()
        if not name:
            raise serializers.ValidationError("Full name cannot be blank.")
        return name

    def validate_phone(self, value: str) -> str:
        phone = value.strip()
        if not phone:
            return ""
        digits = [ch for ch in phone if ch.isdigit()]
        if not PHONE_RE.match(phone) or len(digits) < 7:
            raise serializers.ValidationError("Enter a valid phone number.")
        return phone
