from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CandidateProfileView,
    CertificationViewSet,
    EducationViewSet,
    ExperienceViewSet,
    InternshipViewSet,
    LanguageViewSet,
    ProjectViewSet,
    SkillViewSet,
)

router = DefaultRouter()
router.register("educations", EducationViewSet, basename="candidate-education")
router.register("skills", SkillViewSet, basename="candidate-skill")
router.register("experiences", ExperienceViewSet, basename="candidate-experience")
router.register("internships", InternshipViewSet, basename="candidate-internship")
router.register("projects", ProjectViewSet, basename="candidate-project")
router.register("certifications", CertificationViewSet, basename="candidate-certification")
router.register("languages", LanguageViewSet, basename="candidate-language")

urlpatterns = [
    path("", CandidateProfileView.as_view(), name="candidate-profile"),
    path("", include(router.urls)),
]
