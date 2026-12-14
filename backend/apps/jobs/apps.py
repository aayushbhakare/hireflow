from django.apps import AppConfig


class JobsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.jobs"

    def ready(self) -> None:
        from . import analyzer  # noqa: F401
        from . import application_answers  # noqa: F401
        from . import evaluation_validators  # noqa: F401
        from . import execution_mapping  # noqa: F401
        from . import resume_tailoring  # noqa: F401
        from .evaluation import register_evaluation_signals
        from .execution_auth import register_execution_signals
        from .preparation import register_preparation_signals

        register_evaluation_signals()
        register_preparation_signals()
        register_execution_signals()
