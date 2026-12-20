from datetime import timedelta
import logging
from typing import Any

from celery.exceptions import SoftTimeLimitExceeded
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.candidates.models import CandidateProfile
from apps.portals.models import PortalConnection
from apps.preferences.models import JobPreference

from .analyzer import JobDescriptionInputError, request_job_analysis
from .connectors import CONNECTOR_REGISTRY, get_connector
from .connectors.base import (
    AntiBotBlockedError,
    AuthenticationRequiredError,
    ConnectorError,
    RawDiscoveredJob,
    SessionExpiredError,
    UnsupportedConnectorError,
)
from .models import (
    CanonicalJob,
    DiscoveryRun,
    DiscoverySchedule,
    DiscoverySourceResult,
    JobDescriptionAnalysis,
)
from .network import validate_public_https_url
from .normalization import upsert_normalized_job

logger = logging.getLogger(__name__)

User = get_user_model()
MAX_PAGES_PER_SOURCE = 2
STALE_DISCOVERY_SECONDS = 180
MIN_JD_ANALYSIS_LEN = 30


def build_discovery_criteria(user) -> dict[str, Any]:
    pref = JobPreference.objects.filter(user=user).first()
    profile_skills: list[str] = []
    profile = CandidateProfile.objects.filter(user=user).prefetch_related("skills").first()
    if profile is not None:
        profile_skills = [s.name for s in profile.skills.filter(category="technical")[:10]]

    if pref is None:
        return {
            "user_id": user.id,
            "target_roles": [],
            "skills": profile_skills,
            "preferred_locations": [],
            "work_modes": [],
            "employment_types": [],
            "excluded_companies": [],
            "industries": [],
            "salary_min": None,
            "salary_max": None,
            "salary_currency": "",
            "experience_level": "",
        }

    skills = list(dict.fromkeys([*(pref.preferred_skills or []), *profile_skills]))[:15]
    return {
        "user_id": user.id,
        "target_roles": list(pref.target_roles or []),
        "skills": skills,
        "preferred_locations": list(pref.preferred_locations or []),
        "work_modes": list(pref.work_modes or []),
        "employment_types": list(pref.employment_types or []),
        "excluded_companies": list(pref.excluded_companies or []),
        "industries": list(pref.preferred_industries or []),
        "salary_min": pref.salary_min,
        "salary_max": pref.salary_max,
        "salary_currency": pref.salary_currency,
        "experience_level": pref.experience_level,
    }


def get_or_create_schedule(user) -> DiscoverySchedule:
    schedule, created = DiscoverySchedule.objects.get_or_create(
        user=user,
        defaults={
            "is_enabled": False,
            "interval_minutes": 360,
            "enabled_sources": ["remotive"],
            "source_configs": {},
            "run_ai_analysis": True,
        },
    )
    if created and not schedule.enabled_sources:
        schedule.enabled_sources = ["remotive"]
        schedule.save(update_fields=["enabled_sources", "updated_at"])
    return schedule


def get_connector_catalog_for_user(user) -> list[dict[str, Any]]:
    schedule = get_or_create_schedule(user)
    connections = {c.portal: c for c in PortalConnection.objects.filter(user=user)}
    configs = schedule.source_configs or {}
    enabled_set = set(schedule.enabled_sources or [])

    items: list[dict[str, Any]] = []
    for key, connector in CONNECTOR_REGISTRY.items():
        cap = connector.get_capabilities()
        conn = connections.get(key)
        cfg = configs.get(key) if isinstance(configs.get(key), dict) else {}
        conn_state, conn_msg = connector.validate_connection(user, connection=conn, config=cfg)

        items.append(
            {
                **cap,
                "connection_state": conn_state,
                "connection_message": conn_msg,
                "portal_connection_id": str(conn.id) if conn else None,
                "portal_status": conn.status if conn else None,
                "last_verified_at": conn.last_verified_at.isoformat() if conn and conn.last_verified_at else None,
                "enabled_in_schedule": key in enabled_set,
                "configured_urls": list(cfg.get("urls") or []) if key == "company_portal" else [],
            }
        )
    return items


def validate_company_urls(urls: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in urls:
        val = str(raw or "").strip()
        if not val:
            continue
        validated = validate_public_https_url(val)
        if validated not in cleaned:
            cleaned.append(validated)
    return cleaned[:10]


def _default_sources_for_user(user, schedule: DiscoverySchedule) -> list[str]:
    configured = [s for s in (schedule.enabled_sources or []) if s in CONNECTOR_REGISTRY]
    if configured:
        return configured
    defaults = ["remotive"]
    has_company_urls = bool((schedule.source_configs or {}).get("company_portal", {}).get("urls")) or PortalConnection.objects.filter(
        user=user, portal="company_portal"
    ).exclude(portal_url="").exists()
    if has_company_urls:
        defaults.append("company_portal")
    return defaults


def create_discovery_run(
    user,
    *,
    sources: list[str] | None = None,
    trigger_type: str = DiscoveryRun.TRIGGER_MANUAL,
) -> tuple[DiscoveryRun, bool]:
    """Create a pending DiscoveryRun and per-source rows unless an overlapping run is active."""
    schedule = get_or_create_schedule(user)
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_DISCOVERY_SECONDS)

    if sources is None:
        target_sources = _default_sources_for_user(user, schedule)
    else:
        target_sources = list(dict.fromkeys(str(s).strip() for s in sources if str(s).strip()))

    if not target_sources:
        raise ValueError("Select at least one job discovery source.")
    unknown = [s for s in target_sources if s not in CONNECTOR_REGISTRY]
    if unknown:
        raise ValueError(f"Unsupported discovery source(s): {', '.join(unknown)}")

    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        active = (
            DiscoveryRun.objects.select_for_update()
            .filter(
                user=user,
                status__in={DiscoveryRun.STATUS_PENDING, DiscoveryRun.STATUS_RUNNING},
                updated_at__gte=stale_cutoff,
            )
            .first()
        )
        if active is not None:
            return active, False

        now = timezone.now()
        run = DiscoveryRun.objects.create(
            user=user,
            trigger_type=trigger_type,
            status=DiscoveryRun.STATUS_PENDING,
            sources_requested=target_sources,
        )
        for src in target_sources:
            DiscoverySourceResult.objects.create(
                run=run,
                user=user,
                source=src,
                status=DiscoverySourceResult.STATUS_PENDING,
            )

        schedule.last_run_at = now
        if schedule.is_enabled:
            schedule.next_run_at = now + timedelta(minutes=schedule.interval_minutes)
        schedule.save(update_fields=["last_run_at", "next_run_at", "updated_at"])
        return run, True


def sync_canonical_job_from_analysis(analysis: JobDescriptionAnalysis) -> None:
    """Propagate validated Phase 6 JD structured extraction onto linked CanonicalJob entries without overwriting facts."""
    if analysis.status != JobDescriptionAnalysis.STATUS_COMPLETED:
        return
    data = analysis.structured_data or {}
    tech = data.get("technical_requirements") or {}
    other = data.get("other_requirements") or {}
    job_info = data.get("job_info") or {}

    def _names(items: list) -> list[str]:
        return [str(x.get("name") or "").strip() for x in (items or []) if isinstance(x, dict) and x.get("name")][:25]

    for job in CanonicalJob.objects.filter(analysis=analysis):
        changed: list[str] = []
        mapping = {
            "programming_languages": _names(tech.get("programming_languages")),
            "frameworks": _names(tech.get("frameworks")),
            "databases": _names(tech.get("databases")),
            "tools": _names(tech.get("tools")),
            "required_skills": _names(tech.get("required_skills")),
            "preferred_skills": _names(tech.get("preferred_skills")),
            "certifications": _names(other.get("certifications")),
            "education_requirements": [
                str(e.get("requirement") or "").strip()
                for e in (job_info.get("education_requirements") or [])
                if isinstance(e, dict) and e.get("requirement")
            ][:15],
        }
        for field_name, values in mapping.items():
            if values:
                setattr(job, field_name, values)
                changed.append(field_name)

        if job.employment_type == "unknown":
            emp = str((job_info.get("employment_type") or {}).get("value") or "unknown")
            if emp != "unknown":
                job.employment_type = emp
                changed.append("employment_type")

        if job.work_arrangement == "unknown":
            wm = str((job_info.get("work_arrangement") or {}).get("value") or "unknown")
            if wm != "unknown":
                job.work_arrangement = wm
                changed.append("work_arrangement")

        if job.seniority == "unknown":
            sen = str(other.get("seniority_level") or "unknown")
            if sen != "unknown":
                job.seniority = sen
                changed.append("seniority")

        if not job.industry and other.get("domain_industry"):
            job.industry = str(other["domain_industry"])[:120]
            changed.append("industry")

        if not job.salary_text:
            sal = job_info.get("salary_range") or {}
            if sal.get("status") == "stated" and sal.get("text"):
                job.salary_text = str(sal["text"])[:160]
                changed.append("salary_text")

        if not job.experience_text:
            exp = job_info.get("experience_requirement") or {}
            if exp.get("summary"):
                job.experience_text = str(exp["summary"])[:160]
                changed.append("experience_text")

        if changed:
            changed.append("updated_at")
            job.save(update_fields=changed)


def _attach_jd_analysis_if_enabled(job: CanonicalJob, user, *, run_ai: bool, enqueue_fn) -> None:
    if not run_ai or job.description_status != CanonicalJob.DESCRIPTION_AVAILABLE:
        return
    if len((job.description or "").strip()) < MIN_JD_ANALYSIS_LEN:
        return
    try:
        analysis, should_enqueue = request_job_analysis(
            user=user,
            raw_description=job.description,
            source_type=JobDescriptionAnalysis.SOURCE_CONNECTOR,
            title_hint=job.title,
            company_hint=job.company_name,
        )
    except JobDescriptionInputError:
        return
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        logger.warning("Failed attaching JD analysis to canonical_job=%s", job.id)
        return

    if job.analysis_id != analysis.id:
        CanonicalJob.objects.filter(pk=job.pk).update(analysis=analysis, updated_at=timezone.now())
        job.analysis = analysis

    if analysis.status == JobDescriptionAnalysis.STATUS_COMPLETED:
        sync_canonical_job_from_analysis(analysis)
    elif should_enqueue:
        enqueue_fn(str(analysis.id))


def finalize_run_if_complete(run_id: str) -> DiscoveryRun | None:
    with transaction.atomic():
        run = DiscoveryRun.objects.select_for_update().filter(pk=run_id).first()
        if run is None:
            return None
        results = list(DiscoverySourceResult.objects.filter(run=run))
        run.total_retrieved = sum(r.retrieved_count for r in results)
        run.new_jobs_count = sum(r.new_count for r in results)
        run.updated_jobs_count = sum(r.updated_count for r in results)
        run.duplicate_listings_count = sum(r.duplicate_count for r in results)
        run.skipped_count = sum(r.skipped_count for r in results)
        run.missing_description_count = sum(r.missing_description_count for r in results)

        if any(r.status in {DiscoverySourceResult.STATUS_PENDING, DiscoverySourceResult.STATUS_RUNNING} for r in results):
            if run.status == DiscoveryRun.STATUS_PENDING:
                run.status = DiscoveryRun.STATUS_RUNNING
                run.started_at = run.started_at or timezone.now()
            run.save()
            return run

        completed_sources = [r for r in results if r.status == DiscoverySourceResult.STATUS_COMPLETED]
        problem_sources = [
            r
            for r in results
            if r.status in {
                DiscoverySourceResult.STATUS_FAILED,
                DiscoverySourceResult.STATUS_SESSION_EXPIRED,
                DiscoverySourceResult.STATUS_UNSUPPORTED,
            }
        ]

        now = timezone.now()
        run.completed_at = now
        if completed_sources and problem_sources:
            run.status = DiscoveryRun.STATUS_PARTIAL
        elif problem_sources and not completed_sources:
            run.status = DiscoveryRun.STATUS_FAILED
        else:
            run.status = DiscoveryRun.STATUS_COMPLETED
        run.save()

        if run.status in {DiscoveryRun.STATUS_COMPLETED, DiscoveryRun.STATUS_PARTIAL}:
            schedule = DiscoverySchedule.objects.filter(user=run.user).first()
            if schedule is not None:
                schedule.last_success_at = now
                if schedule.is_enabled:
                    schedule.next_run_at = now + timedelta(minutes=schedule.interval_minutes)
                schedule.save(update_fields=["last_success_at", "next_run_at", "updated_at"])
        return run


def run_source_discovery(source_result_id: str, *, enqueue_analysis_fn) -> str:
    """Execute discovery for one isolated source result without affecting peer sources."""
    stale_cutoff = timezone.now() - timedelta(seconds=STALE_DISCOVERY_SECONDS)
    with transaction.atomic():
        sr = (
            DiscoverySourceResult.objects.select_for_update(of=("self",))
            .select_related("run", "user")
            .filter(pk=source_result_id)
            .first()
        )
        if sr is None:
            return "missing"
        if sr.status in DiscoverySourceResult.TERMINAL_STATUSES:
            return "skipped"
        if sr.status == DiscoverySourceResult.STATUS_RUNNING and sr.updated_at >= stale_cutoff:
            return "skipped"
        now = timezone.now()
        sr.status = DiscoverySourceResult.STATUS_RUNNING
        sr.started_at = sr.started_at or now
        sr.error_code = ""
        sr.error_message = ""
        sr.save(update_fields=["status", "started_at", "error_code", "error_message", "updated_at"])
        DiscoveryRun.objects.filter(pk=sr.run_id, status=DiscoveryRun.STATUS_PENDING).update(
            status=DiscoveryRun.STATUS_RUNNING,
            started_at=now,
            updated_at=now,
        )

    connector = get_connector(sr.source)
    schedule = DiscoverySchedule.objects.filter(user=sr.user).first()
    run_ai = schedule.run_ai_analysis if schedule is not None else True
    src_cfg = (schedule.source_configs or {}).get(sr.source, {}) if schedule else {}
    connection = PortalConnection.objects.filter(user=sr.user, portal=sr.source).first()
    criteria = build_discovery_criteria(sr.user)

    retrieved = new_cnt = upd_cnt = dup_cnt = skip_cnt = missing_desc_cnt = pages_fetched = 0

    try:
        cursor = None
        for page_num in range(1, MAX_PAGES_PER_SOURCE + 1):
            page_result = connector.discover_jobs(
                criteria,
                connection=connection,
                config=src_cfg,
                page=page_num,
                cursor=cursor,
            )
            pages_fetched += 1
            retrieved += len(page_result.jobs)
            filtered_jobs, filtered_skipped = connector.filter_jobs_by_criteria(page_result.jobs, criteria)
            skip_cnt += filtered_skipped

            for raw_job in filtered_jobs:
                raw_job.description = connector.get_job_description(raw_job, connection=connection)
                action, canonical_job, needs_analysis = upsert_normalized_job(sr.user, raw_job)
                from .batch import record_batch_discovery_sighting

                record_batch_discovery_sighting(str(sr.run_id), canonical_job, action)
                if action == "created":
                    new_cnt += 1
                elif action == "updated":
                    upd_cnt += 1
                else:
                    dup_cnt += 1
                if canonical_job.description_status == CanonicalJob.DESCRIPTION_MISSING:
                    missing_desc_cnt += 1
                elif needs_analysis:
                    _attach_jd_analysis_if_enabled(
                        canonical_job,
                        sr.user,
                        run_ai=run_ai,
                        enqueue_fn=enqueue_analysis_fn,
                    )

            if not page_result.has_next:
                break
            cursor = page_result.next_cursor

        sr.status = DiscoverySourceResult.STATUS_COMPLETED
        sr.pages_fetched = pages_fetched
        sr.retrieved_count = retrieved
        sr.new_count = new_cnt
        sr.updated_count = upd_cnt
        sr.duplicate_count = dup_cnt
        sr.skipped_count = skip_cnt
        sr.missing_description_count = missing_desc_cnt
        sr.completed_at = timezone.now()
        sr.save()
        finalize_run_if_complete(str(sr.run_id))
        return "completed"

    except UnsupportedConnectorError as exc:
        final_status = DiscoverySourceResult.STATUS_UNSUPPORTED
        err_code = exc.code
        err_msg = str(exc)[:255]
    except SessionExpiredError as exc:
        final_status = DiscoverySourceResult.STATUS_SESSION_EXPIRED
        err_code = exc.code
        err_msg = str(exc)[:255]
    except (AuthenticationRequiredError, AntiBotBlockedError) as exc:
        final_status = DiscoverySourceResult.STATUS_FAILED
        err_code = exc.code
        err_msg = str(exc)[:255]
    except ConnectorError as exc:
        if exc.retryable:
            raise
        final_status = DiscoverySourceResult.STATUS_FAILED
        err_code = exc.code
        err_msg = str(exc)[:255]

    DiscoverySourceResult.objects.filter(pk=sr.id).update(
        status=final_status,
        pages_fetched=pages_fetched,
        retrieved_count=retrieved,
        new_count=new_cnt,
        updated_count=upd_cnt,
        duplicate_count=dup_cnt,
        skipped_count=skip_cnt,
        missing_description_count=missing_desc_cnt,
        error_code=err_code,
        error_message=err_msg,
        completed_at=timezone.now(),
        updated_at=timezone.now(),
    )
    finalize_run_if_complete(str(sr.run_id))
    return final_status


def refresh_single_job(job: CanonicalJob, *, run_ai: bool = True, enqueue_fn=None) -> tuple[str, CanonicalJob]:
    connector = get_connector(job.primary_source)
    primary_listing = job.source_listings.filter(source=job.primary_source).first() or job.source_listings.first()
    if primary_listing is None:
        raise ConnectorError("Job has no source listing reference to refresh.", code="missing_listing")

    connection = PortalConnection.objects.filter(user=job.user, portal=job.primary_source).first()
    raw_job: RawDiscoveredJob = connector.get_job_details(
        primary_listing.external_id,
        primary_listing.listing_url,
        connection=connection,
    )
    action, updated_job, needs_analysis = upsert_normalized_job(job.user, raw_job)
    if needs_analysis and enqueue_fn is not None:
        _attach_jd_analysis_if_enabled(updated_job, job.user, run_ai=run_ai, enqueue_fn=enqueue_fn)
    return action, updated_job
