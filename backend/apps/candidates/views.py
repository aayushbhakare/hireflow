from django.db import IntegrityError, transaction
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import (
    CandidateProfile,
    Certification,
    Education,
    Experience,
    Internship,
    Language,
    Project,
    Skill,
    VerifiedEntryModel,
)
from .serializers import (
    CandidateProfileSerializer,
    CertificationSerializer,
    EducationSerializer,
    ExperienceSerializer,
    InternshipSerializer,
    LanguageSerializer,
    ProjectSerializer,
    SkillSerializer,
)


def _get_profile_or_none(user):
    return (
        CandidateProfile.objects.filter(user=user)
        .prefetch_related(
            "educations",
            "skills",
            "experiences",
            "internships",
            "projects",
            "certifications",
            "languages",
        )
        .first()
    )


class CandidateProfileView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile = _get_profile_or_none(request.user)
        if profile is None:
            return Response({"detail": "Candidate profile not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(CandidateProfileSerializer(profile).data)

    def post(self, request):
        if CandidateProfile.objects.filter(user=request.user).exists():
            return Response({"detail": "Candidate profile already exists."}, status=status.HTTP_400_BAD_REQUEST)
        serializer = CandidateProfileSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                serializer.save(
                    user=request.user,
                    source=VerifiedEntryModel.SOURCE_USER,
                    is_verified=True,
                )
        except IntegrityError:
            return Response({"detail": "Candidate profile already exists."}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def put(self, request):
        return self._update(request, partial=False)

    def patch(self, request):
        return self._update(request, partial=True)

    def _update(self, request, *, partial: bool):
        profile = _get_profile_or_none(request.user)
        if profile is None:
            return Response({"detail": "Candidate profile not found."}, status=status.HTTP_404_NOT_FOUND)
        serializer = CandidateProfileSerializer(profile, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        serializer.save(source=VerifiedEntryModel.SOURCE_USER, is_verified=True)
        return Response(serializer.data)


class CandidateSectionViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return super().get_queryset().filter(profile__user=self.request.user)

    def perform_create(self, serializer):
        profile = CandidateProfile.objects.filter(user=self.request.user).first()
        if profile is None:
            raise ValidationError({"detail": "Create a candidate profile before adding profile sections."})
        try:
            with transaction.atomic():
                serializer.save(
                    profile=profile,
                    source=VerifiedEntryModel.SOURCE_USER,
                    is_verified=True,
                )
        except IntegrityError:
            raise ValidationError({"detail": "This entry conflicts with an existing record on your profile."})

    def perform_update(self, serializer):
        try:
            with transaction.atomic():
                serializer.save(
                    source=VerifiedEntryModel.SOURCE_USER,
                    is_verified=True,
                )
        except IntegrityError:
            raise ValidationError({"detail": "This entry conflicts with an existing record on your profile."})


class EducationViewSet(CandidateSectionViewSet):
    queryset = Education.objects.all()
    serializer_class = EducationSerializer


class SkillViewSet(CandidateSectionViewSet):
    queryset = Skill.objects.all()
    serializer_class = SkillSerializer


class ExperienceViewSet(CandidateSectionViewSet):
    queryset = Experience.objects.all()
    serializer_class = ExperienceSerializer


class InternshipViewSet(CandidateSectionViewSet):
    queryset = Internship.objects.all()
    serializer_class = InternshipSerializer


class ProjectViewSet(CandidateSectionViewSet):
    queryset = Project.objects.all()
    serializer_class = ProjectSerializer


class CertificationViewSet(CandidateSectionViewSet):
    queryset = Certification.objects.all()
    serializer_class = CertificationSerializer


class LanguageViewSet(CandidateSectionViewSet):
    queryset = Language.objects.all()
    serializer_class = LanguageSerializer
