from django.urls import path

from .preparation_views import (
    ApplicationAnswerRegenerateView,
    ApplicationExecutionAuthorizeView,
    ApplicationExecutionDetailView,
    ApplicationExecutionResolveUncertainView,
    ApplicationExecutionSkipView,
    ApplicationExecutionStartView,
    ApplicationPreparationDetailPatchView,
    ApplicationPreparationRefreshView,
)

urlpatterns = [
    path("<uuid:preparation_id>/", ApplicationPreparationDetailPatchView.as_view(), name="application-preparation-detail"),
    path("<uuid:preparation_id>/refresh/", ApplicationPreparationRefreshView.as_view(), name="application-preparation-refresh"),
    path(
        "<uuid:preparation_id>/answers/<uuid:answer_id>/regenerate/",
        ApplicationAnswerRegenerateView.as_view(),
        name="application-answer-regenerate",
    ),
    path(
        "<uuid:preparation_id>/execution/",
        ApplicationExecutionDetailView.as_view(),
        name="application-execution-detail",
    ),
    path(
        "<uuid:preparation_id>/execution/authorize/",
        ApplicationExecutionAuthorizeView.as_view(),
        name="application-execution-authorize",
    ),
    path(
        "<uuid:preparation_id>/execution/start/",
        ApplicationExecutionStartView.as_view(),
        name="application-execution-start",
    ),
    path(
        "<uuid:preparation_id>/execution/skip/",
        ApplicationExecutionSkipView.as_view(),
        name="application-execution-skip",
    ),
    path(
        "<uuid:preparation_id>/execution/resolve-uncertain/",
        ApplicationExecutionResolveUncertainView.as_view(),
        name="application-execution-resolve-uncertain",
    ),
]
