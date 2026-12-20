from typing import Any

from django.utils import timezone

from apps.resumes.models import Resume

from .catalog import PORTAL_MAP
from .models import PortalConnection, PortalResumeState

ATS_UPLOAD_CONNECTORS = {"greenhouse", "lever", "ashby", "workday", "smartrecruiters"}


def _default_company_notes() -> str:
    return (
        "Company career portals accept an explicit resume upload per application rather than "
        "relying on a persistent portal profile resume."
    )


def _default_unsupported_notes(portal_label: str) -> str:
    return (
        f"{portal_label} does not expose an authorized API to inspect the resume currently active "
        "on your portal profile. Confirm which resume is uploaded on the portal before preparing an application."
    )


def provenance_label_for_state(source_method: str) -> str:
    labels = {
        PortalResumeState.SOURCE_CONNECTOR_METADATA: "Connector-verified from portal",
        PortalResumeState.SOURCE_USER_CONFIRMED: "User-confirmed (manual entry — not independently verified by portal)",
        PortalResumeState.SOURCE_NOT_SUPPORTED: "Unverified — automatic portal inspection unavailable",
    }
    return labels.get(source_method, "Unverified — automatic portal inspection unavailable")


def inspect_portal_resume_state(connection: PortalConnection) -> PortalResumeState:
    """Return an honest state record for the resume active on a connected portal."""
    meta = PORTAL_MAP.get(connection.portal, {})
    portal_label = meta.get("name", connection.portal.title())
    now = timezone.now()

    state, _ = PortalResumeState.objects.get_or_create(connection=connection)
    if state.user_confirmed:
        # Preserve explicit user confirmation unless the portal lacks any link metadata.
        if state.status == PortalResumeState.STATUS_KNOWN and not (
            state.matched_library_resume_id or state.detected_resume_name
        ):
            state.status = PortalResumeState.STATUS_UNKNOWN
            state.user_confirmed = False
            state.source_method = PortalResumeState.SOURCE_NOT_SUPPORTED
        state.last_inspected_at = now
        state.save(
            update_fields=[
                "status",
                "user_confirmed",
                "source_method",
                "last_inspected_at",
                "updated_at",
            ]
        )
        return state

    if connection.portal == "company_portal":
        state.status = PortalResumeState.STATUS_NOT_APPLICABLE
        state.source_method = PortalResumeState.SOURCE_NOT_SUPPORTED
        state.comparison_notes = _default_company_notes()
    else:
        needs_reauth = connection.status in {
            PortalConnection.STATUS_EXPIRED,
            PortalConnection.STATUS_ERROR,
            PortalConnection.STATUS_DISCONNECTED,
        }
        state.status = (
            PortalResumeState.STATUS_REQUIRES_USER_ACTION
            if needs_reauth
            else PortalResumeState.STATUS_UNKNOWN
        )
        state.source_method = PortalResumeState.SOURCE_NOT_SUPPORTED
        state.comparison_notes = _default_unsupported_notes(portal_label)

    state.last_inspected_at = now
    state.save(
        update_fields=[
            "status",
            "source_method",
            "comparison_notes",
            "last_inspected_at",
            "updated_at",
        ]
    )
    return state


def confirm_portal_resume_state(
    connection: PortalConnection,
    *,
    status: str | None = None,
    matched_library_resume: Resume | None = None,
    detected_resume_name: str = "",
    detected_resume_version: str = "",
    notes: str = "",
    clear_confirmation: bool = False,
) -> PortalResumeState:
    """Record explicit user confirmation (or clear it) for what resume sits on the portal."""
    state, _ = PortalResumeState.objects.get_or_create(connection=connection)
    now = timezone.now()

    if clear_confirmation:
        state.user_confirmed = False
        state.user_confirmed_at = None
        state.matched_library_resume = None
        state.detected_resume_name = ""
        state.detected_resume_version = ""
        state.source_method = PortalResumeState.SOURCE_NOT_SUPPORTED
        state.comparison_notes = notes or _default_unsupported_notes(
            PORTAL_MAP.get(connection.portal, {}).get("name", connection.portal.title())
        )
        state.status = PortalResumeState.STATUS_UNKNOWN
        state.last_inspected_at = now
        state.save()
        return inspect_portal_resume_state(connection)

    resolved_name = (detected_resume_name or "").strip()
    if not resolved_name and matched_library_resume is not None:
        resolved_name = matched_library_resume.title

    resolved_status = status or (
        PortalResumeState.STATUS_KNOWN
        if (matched_library_resume is not None or resolved_name)
        else PortalResumeState.STATUS_REQUIRES_USER_ACTION
    )

    if resolved_status in {PortalResumeState.STATUS_UNKNOWN, PortalResumeState.STATUS_REQUIRES_USER_ACTION}:
        state.status = resolved_status
        state.source_method = PortalResumeState.SOURCE_NOT_SUPPORTED
        state.matched_library_resume = None
        state.detected_resume_name = ""
        state.detected_resume_version = ""
        state.comparison_notes = (notes or "").strip() or _default_unsupported_notes(
            PORTAL_MAP.get(connection.portal, {}).get("name", connection.portal.title())
        )
        state.user_confirmed = False
        state.user_confirmed_at = None
        state.last_inspected_at = now
        state.save()
        return state

    state.status = resolved_status
    state.source_method = PortalResumeState.SOURCE_USER_CONFIRMED
    state.matched_library_resume = matched_library_resume
    state.detected_resume_name = resolved_name[:255]
    state.detected_resume_version = (detected_resume_version or "").strip()[:120]
    state.comparison_notes = (notes or "").strip()
    state.user_confirmed = True
    state.user_confirmed_at = now
    state.last_inspected_at = now
    state.save()
    return state


def _names_match_resume(detected_name: str, resume: Resume | None) -> bool:
    if not detected_name or resume is None:
        return False
    norm_detected = " ".join(detected_name.lower().split())
    candidates = {
        " ".join(resume.title.lower().split()),
        " ".join((resume.original_filename or "").lower().split()),
    }
    return norm_detected in candidates


def compare_portal_resume_with_recommendation(
    connection: PortalConnection | None,
    recommended_resume: Resume | None,
    *,
    destination_type: str = "",
    destination_connector: str = "",
) -> dict[str, Any]:
    """Compare portal resume state against the recommended HireFlow library resume."""
    rec_id = str(recommended_resume.id) if recommended_resume else None
    rec_title = recommended_resume.title if recommended_resume else None

    # External company ATS boards accept per-application uploads instead of a portal profile default.
    if (
        destination_type in {"company_portal", "employer_career_page", "external_ats"}
        or destination_connector in ATS_UPLOAD_CONNECTORS
    ):
        label = PORTAL_MAP.get(
            connection.portal if connection else "company_portal",
            {},
        ).get("name", "Company Career Portal")
        return {
            "portal_connection_id": str(connection.id) if connection else None,
            "portal": connection.portal if connection else "company_portal",
            "portal_label": label,
            "connection_status": connection.status if connection else "not_connected",
            "portal_resume_state": PortalResumeState.STATUS_NOT_APPLICABLE,
            "source_method": PortalResumeState.SOURCE_NOT_SUPPORTED,
            "provenance_label": "Not applicable — per-application ATS upload",
            "uses_portal_profile_default": False,
            "per_application_upload_supported": True,
            "resume_handling_mode": connection.resume_handling_mode if connection else None,
            "portal_preferred_resume_id": (
                str(connection.preferred_resume_id) if connection and connection.preferred_resume_id else None
            ),
            "detected_resume_name": "",
            "detected_resume_version": "",
            "matched_library_resume_id": None,
            "matched_library_resume_title": None,
            "recommended_resume_id": rec_id,
            "recommended_resume_title": rec_title,
            "user_confirmed": False,
            "user_confirmed_at": None,
            "comparison_result": "not_applicable",
            "requires_user_action": False,
            "action_required_reason": "",
            "explanation": (
                "Target destination is an employer ATS/career site that accepts a resume selection "
                "per application rather than relying on a persistent portal profile resume."
            ),
        }

    if connection is None:
        return {
            "portal_connection_id": None,
            "portal": "",
            "portal_label": "Unconnected Portal",
            "connection_status": "not_connected",
            "portal_resume_state": PortalResumeState.STATUS_REQUIRES_USER_ACTION,
            "source_method": PortalResumeState.SOURCE_NOT_SUPPORTED,
            "provenance_label": provenance_label_for_state(PortalResumeState.SOURCE_NOT_SUPPORTED),
            "uses_portal_profile_default": True,
            "per_application_upload_supported": False,
            "resume_handling_mode": None,
            "portal_preferred_resume_id": None,
            "detected_resume_name": "",
            "detected_resume_version": "",
            "matched_library_resume_id": None,
            "matched_library_resume_title": None,
            "recommended_resume_id": rec_id,
            "recommended_resume_title": rec_title,
            "user_confirmed": False,
            "user_confirmed_at": None,
            "comparison_result": "no_connection",
            "requires_user_action": True,
            "action_required_reason": "Portal connection is missing or not linked; verify which resume you will use on the portal.",
            "explanation": (
                "No connected portal record exists for this destination. Connect the portal or confirm "
                "the active resume manually on the portal website before applying."
            ),
        }

    meta = PORTAL_MAP.get(connection.portal, {})
    label = meta.get("name", connection.portal.title())
    state = inspect_portal_resume_state(connection)
    matched_title = state.matched_library_resume.title if state.matched_library_resume else None
    per_app = bool((meta.get("capabilities") or {}).get("per_application_resume_selection", False))

    base: dict[str, Any] = {
        "portal_connection_id": str(connection.id),
        "portal": connection.portal,
        "portal_label": label,
        "connection_status": connection.status,
        "portal_resume_state": state.status,
        "source_method": state.source_method,
        "provenance_label": provenance_label_for_state(state.source_method),
        "uses_portal_profile_default": not per_app,
        "per_application_upload_supported": per_app,
        "resume_handling_mode": connection.resume_handling_mode,
        "portal_preferred_resume_id": str(connection.preferred_resume_id) if connection.preferred_resume_id else None,
        "detected_resume_name": state.detected_resume_name,
        "detected_resume_version": state.detected_resume_version,
        "matched_library_resume_id": str(state.matched_library_resume_id) if state.matched_library_resume_id else None,
        "matched_library_resume_title": matched_title,
        "recommended_resume_id": rec_id,
        "recommended_resume_title": rec_title,
        "user_confirmed": state.user_confirmed,
        "user_confirmed_at": state.user_confirmed_at.isoformat() if state.user_confirmed_at else None,
    }

    if connection.status == PortalConnection.STATUS_DISCONNECTED:
        return {
            **base,
            "portal_resume_state": PortalResumeState.STATUS_REQUIRES_USER_ACTION,
            "comparison_result": "unknown",
            "requires_user_action": True,
            "action_required_reason": f"{label} connection is disconnected; reconnect and verify the active portal resume.",
            "explanation": f"{label} is currently disconnected, so its active resume state requires confirmation after reconnecting.",
        }

    if state.status == PortalResumeState.STATUS_NOT_APPLICABLE:
        return {
            **base,
            "comparison_result": "not_applicable",
            "requires_user_action": False,
            "action_required_reason": "",
            "explanation": state.comparison_notes or _default_company_notes(),
        }

    if state.status == PortalResumeState.STATUS_KNOWN and (
        state.matched_library_resume_id or state.detected_resume_name
    ):
        if recommended_resume is None:
            return {
                **base,
                "comparison_result": "unknown",
                "requires_user_action": True,
                "action_required_reason": "No recommended resume selected yet to compare against the portal resume.",
                "explanation": (
                    f"{label} currently has '{state.detected_resume_name or matched_title}', "
                    "but no HireFlow resume is recommended yet for comparison."
                ),
            }

        is_match = (
            state.matched_library_resume_id == recommended_resume.id
            or (
                state.matched_library_resume_id is None
                and _names_match_resume(state.detected_resume_name, recommended_resume)
            )
        )
        portal_resume_desc = state.detected_resume_name or matched_title or "Confirmed resume"
        prefix = (
            f"User-confirmed {label} resume ('{portal_resume_desc}')"
            if state.source_method == PortalResumeState.SOURCE_USER_CONFIRMED
            else f"{label} profile resume ('{portal_resume_desc}')"
        )
        if is_match:
            return {
                **base,
                "comparison_result": "match",
                "requires_user_action": False,
                "action_required_reason": "",
                "explanation": (
                    f"{prefix} matches HireFlow's recommended resume ('{recommended_resume.title}')."
                ),
            }

        return {
            **base,
            "portal_resume_state": PortalResumeState.STATUS_REQUIRES_USER_ACTION,
            "comparison_result": "mismatch",
            "requires_user_action": True,
            "action_required_reason": (
                f"{prefix} differs from recommended '{recommended_resume.title}'."
            ),
            "explanation": (
                f"{prefix} does not match HireFlow's recommended '{recommended_resume.title}' for this job. "
                "Review and manually update the portal resume before applying; "
                "HireFlow will never replace your portal resume automatically."
            ),
        }

    return {
        **base,
        "comparison_result": "unknown",
        "requires_user_action": True,
        "action_required_reason": f"Confirm which resume is uploaded on {label} before proceeding.",
        "explanation": state.comparison_notes or _default_unsupported_notes(label),
    }
