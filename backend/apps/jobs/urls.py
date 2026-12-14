from django.urls import path

from .views import (
    JobDescriptionAnalysisDetailView,
    JobDescriptionAnalysisListCreateView,
    JobDescriptionAnalysisRetryView,
)

urlpatterns = [
    path("analyses/", JobDescriptionAnalysisListCreateView.as_view(), name="job-analysis-list-create"),
    path("analyses/<uuid:analysis_id>/", JobDescriptionAnalysisDetailView.as_view(), name="job-analysis-detail"),
    path("analyses/<uuid:analysis_id>/retry/", JobDescriptionAnalysisRetryView.as_view(), name="job-analysis-retry"),
]
