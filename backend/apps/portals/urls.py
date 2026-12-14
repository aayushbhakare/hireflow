from django.urls import path

from .views import (
    PortalCheckView,
    PortalDetailView,
    PortalDisconnectView,
    PortalListCreateView,
    PortalReconnectView,
    PortalSessionView,
)

from .resume_state_views import PortalResumeStateConfirmView, PortalResumeStateView

urlpatterns = [
    path("", PortalListCreateView.as_view(), name="portal-list-create"),
    path("<uuid:connection_id>/", PortalDetailView.as_view(), name="portal-detail"),
    path("<uuid:connection_id>/reconnect/", PortalReconnectView.as_view(), name="portal-reconnect"),
    path("<uuid:connection_id>/disconnect/", PortalDisconnectView.as_view(), name="portal-disconnect"),
    path("<uuid:connection_id>/check/", PortalCheckView.as_view(), name="portal-check"),
    path("<uuid:connection_id>/session/", PortalSessionView.as_view(), name="portal-session"),
    path("<uuid:portal_id>/resume-state/", PortalResumeStateView.as_view(), name="portal-resume-state"),
    path("<uuid:portal_id>/resume-state/confirm/", PortalResumeStateConfirmView.as_view(), name="portal-resume-state-confirm"),
]
