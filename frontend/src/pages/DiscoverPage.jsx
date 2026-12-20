import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Icon,
  Input,
  Modal,
  PageHeader,
  Select,
  Skeleton,
} from '../components/UI';
import { apiJson as apiFetch, formatDate, formatError, safeExternalUrl, titleCase } from '../lib/api';

function eligibilityTone(status) {
  if (status === 'eligible') return 'verified';
  if (status === 'ineligible') return 'error';
  if (status === 'unknown') return 'warning';
  return 'neutral';
}

function priorityTone(p) {
  if (p === 'high') return 'primary';
  if (p === 'medium') return 'warning';
  if (p === 'low') return 'neutral';
  return 'neutral';
}

export default function DiscoverPage() {
  const [connectors, setConnectors] = useState([]);
  const [schedule, setSchedule] = useState(null);
  const [runs, setRuns] = useState([]);
  const [jobs, setJobs] = useState([]);
  const [jobCount, setJobCount] = useState(0);
  const [selectedSources, setSelectedSources] = useState([]);
  const [companyUrls, setCompanyUrls] = useState('');
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [alert, setAlert] = useState(null);

  // Filters (location is strictly Discovery Filter Only)
  const [filters, setFilters] = useState({
    q: '',
    source: '',
    location: '',
    work_arrangement: '',
    eligibility: '',
    priority: '',
  });

  // Split evaluation panel (desktop) / modal (mobile)
  const [selectedJob, setSelectedJob] = useState(null);
  const [evaluation, setEvaluation] = useState(null);
  const [evalLoading, setEvalLoading] = useState(false);
  const [mobileEvalOpen, setMobileEvalOpen] = useState(false);

  const loadJobs = useCallback(async (activeFilters) => {
    const params = new URLSearchParams();
    Object.entries(activeFilters || {}).forEach(([k, v]) => {
      if (v && String(v).trim()) params.set(k, String(v).trim());
    });
    const query = params.toString() ? `?${params.toString()}` : '';
    const data = await apiFetch(`/api/jobs/discovered/${query}`);
    const list = Array.isArray(data) ? data : data?.results || [];
    setJobs(list);
    setJobCount(typeof data?.count === 'number' ? data.count : list.length);
  }, []);

  const loadMeta = useCallback(async () => {
    const [connRes, schedRes, runsRes] = await Promise.all([
      apiFetch('/api/jobs/discovery/connectors/'),
      apiFetch('/api/jobs/discovery/schedule/').catch(() => null),
      apiFetch('/api/jobs/discovery/runs/').catch(() => []),
    ]);
    const connList = Array.isArray(connRes) ? connRes : connRes?.connectors || connRes?.results || [];
    setConnectors(connList);
    setSelectedSources((prev) =>
      prev.length > 0
        ? prev
        : connList
            .filter((c) => c.support_level && c.support_level !== 'unsupported' && c.enabled !== false)
            .map((c) => c.source || c.id || c.key)
    );
    setSchedule(schedRes);
    setRuns(Array.isArray(runsRes) ? runsRes : runsRes?.results || []);
  }, []);

  useEffect(() => {
    (async () => {
      try {
        await Promise.all([loadMeta(), loadJobs(filters)]);
      } catch (err) {
        setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Unable to load discovery workspace.') });
      } finally {
        setLoading(false);
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Poll active runs
  useEffect(() => {
    const active = runs.some((r) => r.status === 'pending' || r.status === 'running' || r.status === 'processing');
    if (!active) return undefined;
    const t = setInterval(() => {
      loadMeta().catch(() => {});
      loadJobs(filters).catch(() => {});
    }, 3500);
    return () => clearInterval(t);
  }, [runs, loadMeta, loadJobs, filters]);

  const handleRunDiscovery = async () => {
    setRunning(true);
    setAlert(null);
    try {
      const payload = {};
      if (selectedSources.length > 0) payload.sources = selectedSources;
      const urls = companyUrls
        .split('\n')
        .map((u) => u.trim())
        .filter(Boolean);
      if (urls.length > 0) {
        payload.source_configs = { company_career_urls: urls };
      }
      await apiFetch('/api/jobs/discovery/runs/', {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      setAlert({ tone: 'success', text: 'Discovery run queued.' });
      await Promise.all([loadMeta(), loadJobs(filters)]);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not start discovery run.') });
    } finally {
      setRunning(false);
    }
  };

  const handleToggleSchedule = async () => {
    if (!schedule) return;
    const action = schedule.is_enabled ? 'pause' : 'resume';
    try {
      const res = await apiFetch(`/api/jobs/discovery/schedule/${action}/`, { method: 'POST' });
      setSchedule(res);
      setAlert({ tone: 'success', text: `Scheduled discovery ${action}d.` });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, `Could not ${action} schedule.`) });
    }
  };

  const handleApplyFilters = async (e) => {
    e.preventDefault();
    try {
      await loadJobs(filters);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Failed to filter jobs.') });
    }
  };

  const openJobEvaluation = async (job) => {
    setSelectedJob(job);
    setEvalLoading(true);
    setEvaluation(null);
    if (window.innerWidth < 1024) setMobileEvalOpen(true);
    try {
      const [detail, evalData] = await Promise.all([
        apiFetch(`/api/jobs/discovered/${job.id}/`).catch(() => job),
        apiFetch(`/api/jobs/${job.id}/evaluation/`).catch(() => null),
      ]);
      setSelectedJob(detail);
      setEvaluation(evalData && evalData.id ? evalData : null);
    } finally {
      setEvalLoading(false);
    }
  };

  const handleEvaluate = async (jobId, retry = false) => {
    setEvalLoading(true);
    setAlert(null);
    try {
      const url = retry ? `/api/jobs/${jobId}/evaluation/retry/` : `/api/jobs/${jobId}/evaluate/`;
      const data = await apiFetch(url, { method: 'POST', body: JSON.stringify({}) });
      setEvaluation(data);
      setAlert({ tone: 'info', text: 'Phase 8 evaluation triggered.' });
      await loadJobs(filters);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Evaluation failed.') });
    } finally {
      setEvalLoading(false);
    }
  };

  const toggleSource = (key) => {
    setSelectedSources((prev) => (prev.includes(key) ? prev.filter((s) => s !== key) : [...prev, key]));
  };

  const renderEvalContent = () => {
    if (!selectedJob) {
      return (
        <EmptyState
          icon="analytics"
          title="Select a discovered job"
          description="Inspect eligibility checks, explainable suitability scoring, priority, and source links."
        />
      );
    }

    const ev = evaluation || selectedJob.evaluation_summary;
    const applyHref = safeExternalUrl(selectedJob.application_url || selectedJob.canonical_url);

    return (
      <div className="space-y-4">
        <div className="border-b border-surface-variant pb-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h3 className="font-display text-base font-semibold text-on-surface">{selectedJob.title}</h3>
              <p className="text-sm text-on-surface-variant">{selectedJob.company_name || 'Unknown company'}</p>
            </div>
            {ev?.priority_category && (
              <Badge tone={priorityTone(ev.priority_category)}>
                {titleCase(ev.priority_category)} Priority
              </Badge>
            )}
          </div>
          <div className="mt-2 flex flex-wrap gap-2 text-xs text-on-surface-variant">
            <span className="inline-flex items-center gap-1">
              <Icon name="location_on" className="text-[14px]" />
              {selectedJob.location || 'Unknown'} (Filter only)
            </span>
            {selectedJob.work_arrangement && <span>· {titleCase(selectedJob.work_arrangement)}</span>}
            {selectedJob.salary_text ? <span>· {selectedJob.salary_text}</span> : <span>· Salary unknown</span>}
          </div>
          <div className="mt-3 flex flex-wrap gap-2">
            <Link
              to={`/jobs/${selectedJob.id}/prepare`}
              className="inline-flex items-center gap-1.5 rounded-[6px] bg-primary px-3 py-1.5 text-xs font-medium text-white transition hover:bg-primary-container"
            >
              <Icon name="fact_check" className="text-[15px]" />
              Prepare Application
            </Link>
            <Button
              size="sm"
              variant="secondary"
              icon="play_arrow"
              loading={evalLoading}
              onClick={() => handleEvaluate(selectedJob.id, Boolean(evaluation?.id))}
            >
              {evaluation?.id ? 'Re-evaluate' : 'Run Evaluation'}
            </Button>
            {applyHref && (
              <a
                href={applyHref}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded-[6px] border border-outline-variant px-3 py-1.5 text-xs font-medium text-on-surface hover:bg-surface-low"
              >
                <Icon name="open_in_new" className="text-[14px]" />
                Listing
              </a>
            )}
          </div>
        </div>

        {evalLoading ? (
          <Skeleton className="h-32" />
        ) : !ev ? (
          <Alert tone="info">Not evaluated yet. Run Phase 8 Evaluation to compute eligibility and suitability.</Alert>
        ) : (
          <div className="space-y-4">
            <div className="grid grid-cols-3 gap-2">
              <div className="rounded-[6px] border border-outline-variant p-2.5 text-center">
                <div className="text-[11px] uppercase tracking-wider text-on-surface-variant">Eligibility</div>
                <div className="mt-1">
                  <Badge tone={eligibilityTone(ev.eligibility_status)}>
                    {titleCase(ev.eligibility_status || 'unknown')}
                  </Badge>
                </div>
              </div>
              <div className="rounded-[6px] border border-outline-variant p-2.5 text-center">
                <div className="text-[11px] uppercase tracking-wider text-on-surface-variant">Suitability</div>
                <div className="mt-1 font-display text-lg font-bold text-on-surface tabular-nums">
                  {ev.suitability_score != null ? `${Math.round(ev.suitability_score)}%` : '—'}
                </div>
              </div>
              <div className="rounded-[6px] border border-outline-variant p-2.5 text-center">
                <div className="text-[11px] uppercase tracking-wider text-on-surface-variant">Completeness</div>
                <div className="mt-1 font-mono text-sm font-semibold text-on-surface tabular-nums">
                  {ev.completeness_pct != null ? `${Math.round(ev.completeness_pct)}%` : '—'}
                </div>
              </div>
            </div>

            {ev.eligibility_summary && (
              <p className="rounded-[6px] bg-surface-low p-3 text-xs text-on-surface">{ev.eligibility_summary}</p>
            )}

            {ev.eligibility_checks?.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  Mandatory Checks
                </h4>
                {ev.eligibility_checks.map((c, idx) => (
                  <div key={idx} className="flex items-start justify-between gap-2 rounded border border-surface-variant p-2 text-xs">
                    <span className="text-on-surface">{c.requirement || c.label || c.name}</span>
                    <Badge tone={c.status === 'met' ? 'verified' : c.status === 'unmet' ? 'error' : 'warning'}>
                      {titleCase(c.status || 'unknown')}
                    </Badge>
                  </div>
                ))}
              </div>
            )}

            {ev.factor_assessments?.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                  Factor Breakdown (Location Excluded)
                </h4>
                {ev.factor_assessments.map((f, idx) => (
                  <div key={idx} className="rounded border border-surface-variant p-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium text-on-surface">{titleCase(f.factor || f.name)}</span>
                      <span className="font-mono text-on-surface-variant tabular-nums">
                        {f.score != null ? `${Math.round(f.score)}%` : 'Unknown'}
                      </span>
                    </div>
                    {f.explanation && <p className="mt-1 text-on-surface-variant">{f.explanation}</p>}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Job Discovery"
        description="Collect normalized jobs from supported connectors and company career boards, inspect deduplicated listings, and run Phase 8 eligibility evaluations."
        actions={
          <div className="flex flex-wrap gap-2">
            {schedule && (
              <Button variant="secondary" icon={schedule.is_enabled ? 'pause' : 'play_arrow'} onClick={handleToggleSchedule}>
                {schedule.is_enabled ? 'Pause Schedule' : 'Resume Schedule'}
              </Button>
            )}
            <Button icon="radar" loading={running} onClick={handleRunDiscovery}>
              Run Discovery
            </Button>
          </div>
        }
      />

      {alert && (
        <Alert tone={alert.tone} onDismiss={() => setAlert(null)}>
          {alert.text}
        </Alert>
      )}

      {/* Connectors & run controls */}
      <Card className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-display text-sm font-semibold text-on-surface">Supported Connectors</h2>
          {runs[0] && (
            <span className="font-mono text-xs text-on-surface-variant">
              Latest run: {titleCase(runs[0].status)} · {runs[0].new_jobs_count || 0} new ·{' '}
              {runs[0].duplicate_listings_count || 0} duplicates
            </span>
          )}
        </div>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {connectors.map((c) => {
            const key = c.source || c.id || c.key;
            const label = c.display_name || c.name || titleCase(key);
            const unsupported = c.support_level === 'unsupported';
            const checked = !unsupported && selectedSources.includes(key);
            return (
              <label
                key={key}
                className={`flex items-start gap-2.5 rounded-[6px] border p-3 transition ${
                  unsupported
                    ? 'cursor-not-allowed border-outline-variant bg-surface-low/50 opacity-65'
                    : checked
                    ? 'cursor-pointer border-primary bg-surface-low'
                    : 'cursor-pointer border-outline-variant bg-white hover:border-primary/40'
                }`}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={unsupported}
                  onChange={() => toggleSource(key)}
                  className="mt-0.5 h-4 w-4 rounded border-outline-variant text-primary disabled:cursor-not-allowed"
                />
                <div className="min-w-0">
                  <div className="text-xs font-semibold text-on-surface">{label}</div>
                  <div className="mt-0.5 text-[11px] text-on-surface-variant">
                    {titleCase(c.access_method || c.support_level || 'Supported connector')}
                  </div>
                </div>
              </label>
            );
          })}
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-on-surface">
            Company Career Board URLs (optional, one Greenhouse/Lever/public board per line)
          </label>
          <textarea
            rows={2}
            value={companyUrls}
            onChange={(e) => setCompanyUrls(e.target.value)}
            placeholder="https://boards.greenhouse.io/example"
            className="w-full rounded border border-outline-variant bg-surface-lowest px-3 py-2 font-mono text-xs text-on-surface transition-colors hover:border-outline/70"
          />
        </div>
      </Card>

      {/* Filters */}
      <Card>
        <form onSubmit={handleApplyFilters} className="grid gap-3 md:grid-cols-6 md:items-end">
          <div className="md:col-span-2">
            <Input
              label="Search title, company, description"
              placeholder="e.g. Django, Backend"
              value={filters.q}
              onChange={(e) => setFilters((f) => ({ ...f, q: e.target.value }))}
            />
          </div>
          <div>
            <Input
              label="Location (Filter Only)"
              placeholder="e.g. Bengaluru"
              value={filters.location}
              onChange={(e) => setFilters((f) => ({ ...f, location: e.target.value }))}
            />
          </div>
          <div>
            <Select
              label="Eligibility"
              value={filters.eligibility}
              onChange={(e) => setFilters((f) => ({ ...f, eligibility: e.target.value }))}
              options={[
                { value: '', label: 'All' },
                { value: 'eligible', label: 'Eligible' },
                { value: 'unknown', label: 'Unknown' },
                { value: 'ineligible', label: 'Ineligible' },
              ]}
            />
          </div>
          <div>
            <Select
              label="Priority"
              value={filters.priority}
              onChange={(e) => setFilters((f) => ({ ...f, priority: e.target.value }))}
              options={[
                { value: '', label: 'All' },
                { value: 'high', label: 'High' },
                { value: 'medium', label: 'Medium' },
                { value: 'low', label: 'Low' },
              ]}
            />
          </div>
          <Button type="submit" icon="filter_list">
            Apply Filters
          </Button>
        </form>
      </Card>

      {/* Split job list + evaluation panel */}
      <div className="grid gap-6 lg:grid-cols-12">
        <div className="space-y-3 lg:col-span-7">
          <div className="flex items-center justify-between px-1">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              Discovered Jobs ({jobCount})
            </h2>
          </div>

          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-28" />
              <Skeleton className="h-28" />
            </div>
          ) : jobs.length === 0 ? (
            <EmptyState
              icon="work_off"
              title="No matching jobs"
              description="Run discovery with a connected source or adjust your filters."
            />
          ) : (
            <div className="space-y-2.5">
              {jobs.map((job) => {
                const ev = job.evaluation_summary;
                const active = selectedJob?.id === job.id;
                return (
                  <button
                    key={job.id}
                    type="button"
                    onClick={() => openJobEvaluation(job)}
                    className={`w-full rounded-[8px] border p-4 text-left transition ${
                      active
                        ? 'border-primary bg-surface-low ring-1 ring-primary/20'
                        : 'border-outline-variant bg-white hover:border-outline-variant'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <p className="font-display text-sm font-semibold text-on-surface">{job.title}</p>
                        <p className="mt-0.5 text-xs text-on-surface-variant">
                          {job.company_name || 'Unknown'} · {job.location || 'Unknown location'}
                        </p>
                      </div>
                      {ev?.suitability_score != null && (
                        <div className="shrink-0 text-right font-display text-base font-bold text-primary tabular-nums">
                          {Math.round(ev.suitability_score)}%
                        </div>
                      )}
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <Badge tone="neutral">{titleCase(job.primary_source || 'source')}</Badge>
                      {ev?.eligibility_status && (
                        <Badge tone={eligibilityTone(ev.eligibility_status)}>
                          {titleCase(ev.eligibility_status)}
                        </Badge>
                      )}
                      {ev?.priority_category && (
                        <Badge tone={priorityTone(ev.priority_category)}>
                          {titleCase(ev.priority_category)}
                        </Badge>
                      )}
                      <span className="ml-auto font-mono text-[11px] text-outline">
                        {formatDate(job.published_at || job.first_discovered_at)}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Desktop split panel */}
        <div className="hidden lg:col-span-5 lg:block">
          <div className="sticky top-20">
            <Card>{renderEvalContent()}</Card>
          </div>
        </div>
      </div>

      {/* Mobile evaluation modal */}
      <Modal
        open={mobileEvalOpen}
        onClose={() => setMobileEvalOpen(false)}
        title="Job Evaluation"
        maxWidth="max-w-3xl"
      >
        {renderEvalContent()}
      </Modal>
    </div>
  );
}
