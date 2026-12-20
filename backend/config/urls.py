import logging

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.db import DatabaseError, connection
from django.urls import include, path
from django.views.generic import TemplateView
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

logger = logging.getLogger(__name__)


@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        logger.exception("Database health check failed")
        return Response({"status": "error", "database": "unavailable"}, status=503)
    return Response({"status": "ok", "database": "ok"})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("", TemplateView.as_view(template_name="home.html"), name="home"),
    path("login/", TemplateView.as_view(template_name="login.html"), name="login-page"),
    path("register/", TemplateView.as_view(template_name="register.html"), name="register-page"),
    path("verify-email/", TemplateView.as_view(template_name="verify_email.html"), name="verify-email-page"),
    path("reset-password/", TemplateView.as_view(template_name="reset_password.html"), name="reset-password-page"),
    path("profile/", TemplateView.as_view(template_name="profile.html"), name="profile-page"),
    path("resumes/", TemplateView.as_view(template_name="resumes.html"), name="resumes-page"),
    path("preferences/", TemplateView.as_view(template_name="preferences.html"), name="preferences-page"),
    path("portals/", TemplateView.as_view(template_name="portals.html"), name="portals-page"),
    path("ai/", TemplateView.as_view(template_name="ai.html"), name="ai-page"),
    path("jobs/discover/", TemplateView.as_view(template_name="jobs_discover.html"), name="job-discover-page"),
    path("jobs/batches/", TemplateView.as_view(template_name="jobs_batches.html"), name="job-batches-page"),
    path("jobs/<uuid:job_id>/prepare/", TemplateView.as_view(template_name="application_prepare.html"), name="job-prepare-page"),
    path("jobs/analyze/", TemplateView.as_view(template_name="job_analysis.html"), name="job-analysis-page"),
    path("api/health/", health, name="health"),
    path("api/auth/", include("apps.accounts.urls")),
    path("api/profile/", include("apps.candidates.urls")),
    path("api/resumes/", include("apps.resumes.urls")),
    path("api/preferences/", include("apps.preferences.urls")),
    path("api/portals/", include("apps.portals.urls")),
    path("api/ai/", include("apps.ai.urls")),
    path("api/jobs/", include("apps.jobs.urls")),
    path("api/tailored-resumes/", include("apps.jobs.tailored_urls")),
    path("api/application-preparations/", include("apps.jobs.preparation_urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
