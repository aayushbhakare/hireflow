from django.urls import path

from .views import (
    ResumeAnalysisView,
    ResumeConfirmProfileView,
    ResumeDetailView,
    ResumeDownloadView,
    ResumeExtractionView,
    ResumeListCreateView,
    ResumeRetryView,
    ResumeSetPreferredView,
)

urlpatterns = [
    path("", ResumeListCreateView.as_view(), name="resume-list-create"),
    path("<uuid:resume_id>/", ResumeDetailView.as_view(), name="resume-detail"),
    path("<uuid:resume_id>/download/", ResumeDownloadView.as_view(), name="resume-download"),
    path("<uuid:resume_id>/extraction/", ResumeExtractionView.as_view(), name="resume-extraction"),
    path("<uuid:resume_id>/analysis/", ResumeAnalysisView.as_view(), name="resume-analysis"),
    path("<uuid:resume_id>/confirm-profile/", ResumeConfirmProfileView.as_view(), name="resume-confirm-profile"),
    path("<uuid:resume_id>/retry/", ResumeRetryView.as_view(), name="resume-retry"),
    path("<uuid:resume_id>/set-preferred/", ResumeSetPreferredView.as_view(), name="resume-set-preferred"),
]
