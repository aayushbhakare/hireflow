import React, { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Input,
  PageHeader,
  Skeleton,
  StatCard,
} from '../components/UI';
import { apiJson as apiFetch, formatDate, formatError, titleCase } from '../lib/api';

const PRIORITIES = ['high', 'medium', 'low'];
const DESTINATIONS = ['greenhouse', 'lever', 'assisted_company_portal'];

function statusTone(s) {
  if (s === 'completed' || s === 'confirmed') return 'verified';
  if (s === 'failed' || s === 'cancelled') return 'error';
  if (s === 'uncertain' || s === 'pending_approval' || s === 'awaiting_decision') return 'warning';
  return 'primary';
}

export default function BatchesPage() {
  const [rules, setRules] = useState(null);
  const [batch, setBatch] = useState(null);
  const [report, setReport] = useState(null);
  const [quota, setQuota] = useState(null);
  const [connectors, setConnectors] = useState([]);
  const [selectedRemaining, setSelectedRemaining] = useState([]);
  const [autoAuthorize, setAutoAuthorize] = useState(false);
  const [confirmStage2, setConfirmStage2] = useState(false);
  const [loading, setLoading] = useState(true);
  const [savingRules, setSavingRules] = useState(false);
  const [acting, setActing] = useState(false);
  const [alert, setAlert] = useState(null);

  const loadAll = useCallback(async () => {
    const [cur, rulesRes, connRes] = await Promise.all([
      apiFetch('/api/jobs/batches/current/'),
      apiFetch('/api/jobs/batches/rules/').catch(() => null),
      apiFetch('/api/jobs/discovery/connectors/').catch(() => []),
    ]);
    setRules(cur.rules || rulesRes?.rules || null);
    setBatch(cur.current_batch || null);
    setReport(cur.report || null);
    setQuota(cur.daily_quota || rulesRes?.daily_quota || null);
    setConnectors(Array.isArray(connRes) ? connRes : connRes?.connectors || connRes?.results || []);
  }, []);

  useEffect(() => {
    loadAll()
      .catch((err) => setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Unable to load batch automation.') }))
      .finally(() => setLoading(false));
  }, [loadAll]);

  // Poll while batch is active
  useEffect(() => {
    const active =
      batch &&
      ['pending', 'discovering', 'evaluating', 'executing', 'stage_1_running', 'stage_2_running'].includes(
        batch.status
      );
    if (!active) return undefined;
    const t = setInterval(() => loadAll().catch(() => {}), 3500);
    return () => clearInterval(t);
  }, [batch, loadAll]);

  const handleSaveRules = async (e) => {
    e.preventDefault();
    if (!rules) return;
    setSavingRules(true);
    setAlert(null);
    try {
      const payload = {
        min_suitability_score: Number(rules.min_suitability_score),
        allowed_priorities: rules.allowed_priorities,
        max_applications_per_batch: Number(rules.max_applications_per_batch),
        max_applications_per_day: Number(rules.max_applications_per_day),
        max_concurrent_executions: Number(rules.max_concurrent_executions),
        allowed_destinations: rules.allowed_destinations,
        require_user_authorization: Boolean(rules.require_user_authorization),
        schedule_enabled: Boolean(rules.schedule_enabled),
        schedule_interval_minutes: Number(rules.schedule_interval_minutes),
        enabled_sources: rules.enabled_sources,
        run_ai_evaluation: Boolean(rules.run_ai_evaluation),
        run_ai_answers: Boolean(rules.run_ai_answers),
      };
      const res = await apiFetch('/api/jobs/batches/rules/', {
        method: 'PATCH',
        body: JSON.stringify(payload),
      });
      setRules(res.rules);
      setQuota(res.daily_quota);
      setAlert({ tone: 'success', text: 'Batch automation rules saved.' });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not save rules.') });
    } finally {
      setSavingRules(false);
    }
  };

  const handleStartBatch = async () => {
    setActing(true);
    setAlert(null);
    try {
      const res = await apiFetch('/api/jobs/batches/', {
        method: 'POST',
        body: JSON.stringify({ auto_authorize_stage_1: autoAuthorize }),
      });
      setBatch(res.current_batch || res.batch || null);
      setReport(res.report || null);
      setQuota(res.daily_quota || quota);
      setAlert({ tone: 'info', text: 'Stage 1 batch started.' });
      await loadAll();
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not start Stage 1 batch.') });
    } finally {
      setActing(false);
    }
  };

  const buildHashMap = (items) => {
    const map = {};
    (items || []).forEach((it) => {
      if (it.payload_hash) map[it.item_id] = it.payload_hash;
    });
    return map;
  };

  const handleStage2 = async (mode) => {
    if (!batch) return;
    setActing(true);
    setAlert(null);
    try {
      let body = {};
      if (mode === 'apply-all') {
        body = {
          confirm_execution: confirmStage2,
          expected_hashes: buildHashMap(report?.remaining_eligible_jobs),
        };
      } else if (mode === 'apply-selected') {
        const chosen = (report?.remaining_eligible_jobs || []).filter((it) =>
          selectedRemaining.includes(it.item_id)
        );
        body = {
          item_ids: selectedRemaining,
          confirm_execution: confirmStage2,
          expected_hashes: buildHashMap(chosen),
        };
      }
      await apiFetch(`/api/jobs/batches/${batch.id}/${mode}/`, {
        method: 'POST',
        body: JSON.stringify(body),
      });
      setSelectedRemaining([]);
      setAlert({ tone: 'success', text: `Stage 2 action "${titleCase(mode)}" submitted.` });
      await loadAll();
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Stage 2 action failed.') });
    } finally {
      setActing(false);
    }
  };

  const handleCancel = async () => {
    if (!batch) return;
    setActing(true);
    try {
      await apiFetch(`/api/jobs/batches/${batch.id}/cancel/`, { method: 'POST' });
      setAlert({ tone: 'warning', text: 'Batch cancellation requested.' });
      await loadAll();
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not cancel batch.') });
    } finally {
      setActing(false);
    }
  };

  const toggleArr = (field, value) => {
    setRules((prev) => {
      const list = prev[field] || [];
      return {
        ...prev,
        [field]: list.includes(value) ? list.filter((x) => x !== value) : [...list, value],
      };
    });
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-24" />
        <Skeleton className="h-64" />
      </div>
    );
  }

  const remaining = report?.remaining_eligible_jobs || [];
  const pendingApproval = report?.pending_approval_jobs || [];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Batch Automation"
        description="Two-stage discovery and controlled application reporting. Temporary batch records expire automatically — no permanent application history is stored."
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-xs text-on-surface">
              <input
                type="checkbox"
                checked={autoAuthorize}
                onChange={(e) => setAutoAuthorize(e.target.checked)}
                disabled={rules?.require_user_authorization !== false}
                className="h-4 w-4 rounded border-outline-variant text-primary"
              />
              Auto-authorize Stage 1
            </label>
            <Button icon="rocket_launch" loading={acting} onClick={handleStartBatch}>
              Run Stage 1 Batch
            </Button>
          </div>
        }
      />

      {alert && (
        <Alert tone={alert.tone} onDismiss={() => setAlert(null)}>
          {alert.text}
        </Alert>
      )}

      {/* Daily quota */}
      {quota && (
        <div className="grid gap-4 sm:grid-cols-3">
          <StatCard
            label="Daily Applications Used"
            value={`${quota.used_today ?? 0} / ${quota.max_per_day ?? rules?.max_applications_per_day ?? 0}`}
            icon="today"
          />
          <StatCard
            label="Remaining Quota Today"
            value={quota.remaining_today ?? Math.max(0, (quota.max_per_day || 0) - (quota.used_today || 0))}
            icon="speed"
          />
          <StatCard
            label="Active Batch Status"
            value={batch ? titleCase(batch.status) : 'Idle'}
            icon="layers"
          />
        </div>
      )}

      {/* Rules form */}
      {rules && (
        <Card>
          <form onSubmit={handleSaveRules} className="space-y-4">
            <div className="flex items-center justify-between border-b border-surface-variant pb-3">
              <h2 className="font-display text-base font-semibold text-on-surface">Automation Rules</h2>
              <Button type="submit" size="sm" loading={savingRules} icon="save">
                Save Rules
              </Button>
            </div>

            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Input
                label="Min Suitability Score (%)"
                type="number"
                min="0"
                max="100"
                value={rules.min_suitability_score}
                onChange={(e) => setRules((r) => ({ ...r, min_suitability_score: e.target.value }))}
              />
              <Input
                label="Max Apps / Batch"
                type="number"
                min="1"
                max="100"
                value={rules.max_applications_per_batch}
                onChange={(e) => setRules((r) => ({ ...r, max_applications_per_batch: e.target.value }))}
              />
              <Input
                label="Max Apps / Day"
                type="number"
                min="1"
                max="200"
                value={rules.max_applications_per_day}
                onChange={(e) => setRules((r) => ({ ...r, max_applications_per_day: e.target.value }))}
              />
              <Input
                label="Max Concurrent"
                type="number"
                min="1"
                max="5"
                value={rules.max_concurrent_executions}
                onChange={(e) => setRules((r) => ({ ...r, max_concurrent_executions: e.target.value }))}
              />
            </div>

            <div className="grid gap-4 md:grid-cols-3">
              <div>
                <div className="mb-1.5 text-xs font-medium text-on-surface">Allowed Priorities</div>
                <div className="flex flex-wrap gap-2">
                  {PRIORITIES.map((p) => (
                    <label key={p} className="inline-flex items-center gap-1.5 text-xs text-on-surface">
                      <input
                        type="checkbox"
                        checked={(rules.allowed_priorities || []).includes(p)}
                        onChange={() => toggleArr('allowed_priorities', p)}
                        className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                      />
                      {titleCase(p)}
                    </label>
                  ))}
                </div>
              </div>
              <div>
                <div className="mb-1.5 text-xs font-medium text-on-surface">Allowed Destinations</div>
                <div className="flex flex-wrap gap-2">
                  {DESTINATIONS.map((d) => (
                    <label key={d} className="inline-flex items-center gap-1.5 text-xs text-on-surface">
                      <input
                        type="checkbox"
                        checked={(rules.allowed_destinations || []).includes(d)}
                        onChange={() => toggleArr('allowed_destinations', d)}
                        className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                      />
                      {titleCase(d)}
                    </label>
                  ))}
                </div>
              </div>
              <div>
                <div className="mb-1.5 text-xs font-medium text-on-surface">Enabled Sources</div>
                <div className="flex flex-wrap gap-2">
                  {connectors.map((c) => {
                    const key = c.source || c.id || c.key;
                    return (
                      <label key={key} className="inline-flex items-center gap-1.5 text-xs text-on-surface">
                        <input
                          type="checkbox"
                          checked={(rules.enabled_sources || []).includes(key)}
                          onChange={() => toggleArr('enabled_sources', key)}
                          className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                        />
                        {c.display_name || titleCase(key)}
                      </label>
                    );
                  })}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-6 border-t border-surface-variant pt-3">
              <label className="inline-flex items-center gap-2 text-xs text-on-surface">
                <input
                  type="checkbox"
                  checked={Boolean(rules.require_user_authorization)}
                  onChange={(e) => setRules((r) => ({ ...r, require_user_authorization: e.target.checked }))}
                  className="h-4 w-4 rounded border-outline-variant text-primary"
                />
                Require explicit user authorization
              </label>
              <label className="inline-flex items-center gap-2 text-xs text-on-surface">
                <input
                  type="checkbox"
                  checked={Boolean(rules.schedule_enabled)}
                  onChange={(e) => setRules((r) => ({ ...r, schedule_enabled: e.target.checked }))}
                  className="h-4 w-4 rounded border-outline-variant text-primary"
                />
                Scheduled runs ({rules.schedule_interval_minutes} min)
              </label>
              <label className="inline-flex items-center gap-2 text-xs text-on-surface">
                <input
                  type="checkbox"
                  checked={Boolean(rules.run_ai_evaluation)}
                  onChange={(e) => setRules((r) => ({ ...r, run_ai_evaluation: e.target.checked }))}
                  className="h-4 w-4 rounded border-outline-variant text-primary"
                />
                Run AI evaluation
              </label>
              <label className="inline-flex items-center gap-2 text-xs text-on-surface">
                <input
                  type="checkbox"
                  checked={Boolean(rules.run_ai_answers)}
                  onChange={(e) => setRules((r) => ({ ...r, run_ai_answers: e.target.checked }))}
                  className="h-4 w-4 rounded border-outline-variant text-primary"
                />
                Draft AI answers
              </label>
            </div>
          </form>
        </Card>
      )}

      {/* Stage 2 Report */}
      {!report ? (
        <EmptyState
          icon="assignment"
          title="No active temporary batch"
          description="Run Stage 1 Batch to discover jobs, evaluate eligibility, and generate an operational Stage 2 report."
        />
      ) : (
        <div className="space-y-4">
          <Card className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surface-variant pb-3">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="font-display text-base font-semibold text-on-surface">Current Batch Report</h2>
                  <Badge tone={statusTone(report.status)}>{titleCase(report.status)}</Badge>
                </div>
                <p className="mt-0.5 font-mono text-xs text-on-surface-variant">
                  Expires: {report.expires_at ? formatDate(report.expires_at) : 'Temporary'}
                </p>
              </div>
              <Button size="sm" variant="danger" icon="stop_circle" loading={acting} onClick={handleCancel}>
                Cancel Batch
              </Button>
            </div>

            <div className="grid gap-3 grid-cols-2 sm:grid-cols-4 lg:grid-cols-6">
              {[
                ['Discovered', report.total_jobs_discovered],
                ['Duplicates', report.duplicate_jobs],
                ['Eligible', report.eligible_jobs],
                ['Confirmed', report.applications_confirmed],
                ['Pending Approval', report.applications_pending_approval],
                ['Uncertain / Failed', (report.applications_uncertain || 0) + (report.applications_failed || 0)],
              ].map(([label, val]) => (
                <div key={label} className="rounded-[6px] border border-outline-variant p-3 text-center">
                  <div className="text-[11px] uppercase tracking-wider text-on-surface-variant">{label}</div>
                  <div className="mt-1 font-display text-xl font-bold text-on-surface tabular-nums">{val ?? 0}</div>
                </div>
              ))}
            </div>

            {report.priority_breakdown && (
              <div className="flex flex-wrap gap-2 text-xs text-on-surface-variant">
                <span>Priority:</span>
                <Badge tone="primary">High: {report.priority_breakdown.high ?? 0}</Badge>
                <Badge tone="warning">Medium: {report.priority_breakdown.medium ?? 0}</Badge>
                <Badge tone="neutral">Low: {report.priority_breakdown.low ?? 0}</Badge>
              </div>
            )}
          </Card>

          {/* Pending approval */}
          {pendingApproval.length > 0 && (
            <Card className="space-y-3">
              <h3 className="font-display text-sm font-semibold text-on-surface">
                Pending Individual Approval ({pendingApproval.length})
              </h3>
              <div className="space-y-2">
                {pendingApproval.map((it) => (
                  <div
                    key={it.item_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-outline-variant p-3"
                  >
                    <div>
                      <p className="text-sm font-medium text-on-surface">{it.title}</p>
                      <p className="text-xs text-on-surface-variant">
                        {it.company_name} · {titleCase(it.destination_connector)}
                      </p>
                    </div>
                    <Link
                      to={`/jobs/${it.canonical_job_id}/prepare`}
                      className="inline-flex items-center gap-1 rounded-[6px] border border-primary px-3 py-1.5 text-xs font-medium text-primary hover:bg-surface-low"
                    >
                      Review &amp; Authorize
                    </Link>
                  </div>
                ))}
              </div>
            </Card>
          )}

          {/* Remaining eligible Stage 2 decisions */}
          <Card className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-surface-variant pb-3">
              <h3 className="font-display text-sm font-semibold text-on-surface">
                Remaining Eligible Jobs ({remaining.length})
              </h3>
              {remaining.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  <label className="mr-2 inline-flex items-center gap-1.5 text-xs text-on-surface">
                    <input
                      type="checkbox"
                      checked={confirmStage2}
                      onChange={(e) => setConfirmStage2(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                    />
                    Confirm execution
                  </label>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={selectedRemaining.length === 0}
                    loading={acting}
                    onClick={() => handleStage2('apply-selected')}
                  >
                    Apply Selected ({selectedRemaining.length})
                  </Button>
                  <Button size="sm" loading={acting} onClick={() => handleStage2('apply-all')}>
                    Apply All
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    loading={acting}
                    onClick={() => handleStage2('skip-remaining')}
                  >
                    Skip Remaining
                  </Button>
                </div>
              )}
            </div>

            {remaining.length === 0 ? (
              <p className="text-xs text-on-surface-variant">No remaining eligible jobs in this batch.</p>
            ) : (
              <div className="space-y-2">
                {remaining.map((it) => (
                  <label
                    key={it.item_id}
                    className="flex cursor-pointer flex-wrap items-center justify-between gap-3 rounded-[6px] border border-outline-variant p-3 hover:border-outline-variant"
                  >
                    <div className="flex items-start gap-3">
                      <input
                        type="checkbox"
                        checked={selectedRemaining.includes(it.item_id)}
                        onChange={() =>
                          setSelectedRemaining((prev) =>
                            prev.includes(it.item_id)
                              ? prev.filter((x) => x !== it.item_id)
                              : [...prev, it.item_id]
                          )
                        }
                        className="mt-1 h-4 w-4 rounded border-outline-variant text-primary"
                      />
                      <div>
                        <p className="text-sm font-medium text-on-surface">{it.title}</p>
                        <p className="text-xs text-on-surface-variant">
                          {it.company_name} · {titleCase(it.destination_connector)} ·{' '}
                          {it.suitability_score != null ? `${Math.round(it.suitability_score)}%` : '—'}
                        </p>
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      {it.requires_sensitive_ack && (
                        <Badge tone="warning">Sensitive Approval Required</Badge>
                      )}
                      <Link
                        to={`/jobs/${it.canonical_job_id}/prepare`}
                        onClick={(e) => e.stopPropagation()}
                        className="text-xs font-medium text-primary hover:underline"
                      >
                        Inspect
                      </Link>
                    </div>
                  </label>
                ))}
              </div>
            )}
          </Card>

          {/* Skipped breakdown */}
          {report.jobs_skipped_with_reasons?.length > 0 && (
            <Card className="space-y-2">
              <h3 className="font-display text-sm font-semibold text-on-surface">
                Skipped Jobs ({report.jobs_skipped_with_reasons.length})
              </h3>
              <div className="max-h-60 space-y-1.5 overflow-y-auto">
                {report.jobs_skipped_with_reasons.map((sk) => (
                  <div
                    key={sk.item_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded border border-surface-variant px-3 py-2 text-xs"
                  >
                    <span className="font-medium text-on-surface">
                      {sk.title} — <span className="font-normal text-on-surface-variant">{sk.company_name}</span>
                    </span>
                    <Badge tone="neutral">{titleCase(sk.reason || sk.state || 'skipped')}</Badge>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
