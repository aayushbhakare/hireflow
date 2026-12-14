from django.urls import path

from .preparation_views import (
    TailoredResumeApproveView,
    TailoredResumeDetailView,
    TailoredResumeDownloadView,
    TailoredResumeRejectView,
)

urlpatterns = [
    path("<uuid:resume_id>/", TailoredResumeDetailView.as_view(), name="tailored-resume-detail"),
    path("<uuid:resume_id>/approve/", TailoredResumeApproveView.as_view(), name="tailored-resume-approve"),
    path("<uuid:resume_id>/reject/", TailoredResumeRejectView.as_view(), name="tailored-resume-reject"),
    path("<uuid:resume_id>/download/", TailoredResumeDownloadView.as_view(), name="tailored-resume-download"),
]
