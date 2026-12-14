from django.urls import path

from .views import (
    CanonicalJobDetailView,
    CanonicalJobListView,
    CanonicalJobRefreshView,
    CanonicalJobSourcesView,
    DiscoveryConnectorCatalogView,
    DiscoveryRunDetailView,
    DiscoveryRunListCreateView,
    DiscoverySchedulePauseView,
    DiscoveryScheduleResumeView,
    DiscoveryScheduleView,
    JobDescriptionAnalysisDetailView,
    JobDescriptionAnalysisListCreateView,
    JobDescriptionAnalysisRetryView,
)

urlpatterns = [
    path("analyses/", JobDescriptionAnalysisListCreateView.as_view(), name="job-analysis-list-create"),
    path("analyses/<uuid:analysis_id>/", JobDescriptionAnalysisDetailView.as_view(), name="job-analysis-detail"),
    path("analyses/<uuid:analysis_id>/retry/", JobDescriptionAnalysisRetryView.as_view(), name="job-analysis-retry"),
    path("discovery/connectors/", DiscoveryConnectorCatalogView.as_view(), name="discovery-connectors"),
    path("discovery/schedule/", DiscoveryScheduleView.as_view(), name="discovery-schedule"),
    path("discovery/schedule/pause/", DiscoverySchedulePauseView.as_view(), name="discovery-schedule-pause"),
    path("discovery/schedule/resume/", DiscoveryScheduleResumeView.as_view(), name="discovery-schedule-resume"),
    path("discovery/runs/", DiscoveryRunListCreateView.as_view(), name="discovery-runs"),
    path("discovery/runs/<uuid:run_id>/", DiscoveryRunDetailView.as_view(), name="discovery-run-detail"),
    path("discovered/", CanonicalJobListView.as_view(), name="discovered-job-list"),
    path("discovered/<uuid:job_id>/", CanonicalJobDetailView.as_view(), name="discovered-job-detail"),
    path("discovered/<uuid:job_id>/sources/", CanonicalJobSourcesView.as_view(), name="discovered-job-sources"),
    path("discovered/<uuid:job_id>/refresh/", CanonicalJobRefreshView.as_view(), name="discovered-job-refresh"),
]
