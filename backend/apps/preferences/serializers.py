from rest_framework import serializers

from .models import JobPreference

VALID_WORK_MODES = {choice[0] for choice in JobPreference.WORK_MODE_CHOICES}
VALID_EMPLOYMENT_TYPES = {choice[0] for choice in JobPreference.EMPLOYMENT_TYPE_CHOICES}


def _clean_text_list(value, *, max_items: int, max_length: int, label: str) -> list[str]:
    if not isinstance(value, list):
        raise serializers.ValidationError(f"{label} must be a list of strings.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise serializers.ValidationError(f"All items in {label} must be text values.")
        text = " ".join(item.split()).strip()
        if not text:
            continue
        if len(text) > max_length:
            raise serializers.ValidationError(f"Each item in {label} must be {max_length} characters or fewer.")
        key = text.lower()
        if key not in seen:
            seen.add(key)
            cleaned.append(text)
    if len(cleaned) > max_items:
        raise serializers.ValidationError(f"{label} cannot contain more than {max_items} entries.")
    return cleaned


def _validate_choice_list(value, valid_choices: set[str], label: str) -> list[str]:
    if not isinstance(value, list):
        raise serializers.ValidationError(f"{label} must be a list.")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or item not in valid_choices:
            allowed = ", ".join(sorted(valid_choices))
            raise serializers.ValidationError(f"Invalid option '{item}' in {label}. Allowed values: {allowed}.")
        if item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned


class JobPreferenceSerializer(serializers.ModelSerializer):
    target_roles = serializers.ListField(required=False, default=list)
    employment_types = serializers.ListField(required=False, default=list)
    work_modes = serializers.ListField(required=False, default=list)
    preferred_locations = serializers.ListField(required=False, default=list)
    preferred_industries = serializers.ListField(required=False, default=list)
    preferred_skills = serializers.ListField(required=False, default=list)
    excluded_companies = serializers.ListField(required=False, default=list)

    class Meta:
        model = JobPreference
        fields = (
            "id",
            "target_roles",
            "salary_min",
            "salary_max",
            "salary_currency",
            "experience_level",
            "min_experience_years",
            "max_experience_years",
            "employment_types",
            "work_modes",
            "preferred_locations",
            "preferred_industries",
            "preferred_skills",
            "excluded_companies",
            "notice_period_days",
            "is_active",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "created_at", "updated_at")

    def validate_target_roles(self, value):
        return _clean_text_list(value, max_items=20, max_length=100, label="target_roles")

    def validate_preferred_locations(self, value):
        return _clean_text_list(value, max_items=20, max_length=100, label="preferred_locations")

    def validate_preferred_industries(self, value):
        return _clean_text_list(value, max_items=20, max_length=100, label="preferred_industries")

    def validate_preferred_skills(self, value):
        return _clean_text_list(value, max_items=40, max_length=80, label="preferred_skills")

    def validate_excluded_companies(self, value):
        return _clean_text_list(value, max_items=50, max_length=120, label="excluded_companies")

    def validate_employment_types(self, value):
        return _validate_choice_list(value, VALID_EMPLOYMENT_TYPES, "employment_types")

    def validate_work_modes(self, value):
        return _validate_choice_list(value, VALID_WORK_MODES, "work_modes")

    def validate_min_experience_years(self, value):
        if value is not None and (value < 0 or value > 50):
            raise serializers.ValidationError("Minimum experience must be between 0 and 50 years.")
        return value

    def validate_max_experience_years(self, value):
        if value is not None and (value < 0 or value > 50):
            raise serializers.ValidationError("Maximum experience must be between 0 and 50 years.")
        return value

    def validate_notice_period_days(self, value):
        if value is not None and value > 365:
            raise serializers.ValidationError("Notice period cannot exceed 365 days.")
        return value

    def validate(self, attrs):
        def current(field, default=None):
            if field in attrs:
                return attrs[field]
            return getattr(self.instance, field, default) if self.instance is not None else default

        salary_min = current("salary_min")
        salary_max = current("salary_max")
        if salary_min is not None and salary_max is not None and salary_max < salary_min:
            raise serializers.ValidationError(
                {"salary_max": "Maximum salary must be greater than or equal to minimum salary."}
            )

        min_exp = current("min_experience_years")
        max_exp = current("max_experience_years")
        if min_exp is not None and max_exp is not None and max_exp < min_exp:
            raise serializers.ValidationError(
                {"max_experience_years": "Maximum experience must be greater than or equal to minimum experience."}
            )

        exp_level = current("experience_level", "")
        if exp_level == JobPreference.EXPERIENCE_FRESHER and min_exp is not None and min_exp > 2:
            raise serializers.ValidationError(
                {"experience_level": "Experience level 'fresher' conflicts with minimum experience above 2 years."}
            )

        has_criteria = any(
            [
                current("target_roles", []),
                current("preferred_locations", []),
                current("preferred_industries", []),
                current("preferred_skills", []),
                current("excluded_companies", []),
                current("employment_types", []),
                current("work_modes", []),
                salary_min is not None,
                salary_max is not None,
                bool(exp_level),
                min_exp is not None,
                max_exp is not None,
                current("notice_period_days") is not None,
            ]
        )
        if not has_criteria:
            raise serializers.ValidationError({"non_field_errors": ["Provide at least one job preference criterion."]})

        return attrs
