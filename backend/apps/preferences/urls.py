from django.urls import path

from .views import JobPreferenceView

urlpatterns = [
    path("", JobPreferenceView.as_view(), name="job-preferences"),
]
