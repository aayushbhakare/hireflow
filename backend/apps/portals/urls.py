from django.urls import path

from .views import (
    PortalCheckView,
    PortalDetailView,
    PortalDisconnectView,
    PortalListCreateView,
    PortalReconnectView,
    PortalSessionView,
)

urlpatterns = [
    path("", PortalListCreateView.as_view(), name="portal-list-create"),
    path("<uuid:connection_id>/", PortalDetailView.as_view(), name="portal-detail"),
    path("<uuid:connection_id>/reconnect/", PortalReconnectView.as_view(), name="portal-reconnect"),
    path("<uuid:connection_id>/disconnect/", PortalDisconnectView.as_view(), name="portal-disconnect"),
    path("<uuid:connection_id>/check/", PortalCheckView.as_view(), name="portal-check"),
    path("<uuid:connection_id>/session/", PortalSessionView.as_view(), name="portal-session"),
]
