from django.urls import path

from .preparation_views import (
    ApplicationAnswerRegenerateView,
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
]
