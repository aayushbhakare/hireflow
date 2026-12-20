import React, { useEffect, useState } from 'react';
import { Alert, Badge, Button, Card, PageHeader, Skeleton, StatCard } from '../components/UI';
import { apiFetch, formatDate, titleCase } from '../lib/api';

export default function AIPage() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  async function load() {
    setError('');
    const res = await apiFetch('/api/ai/status/');
    if (!res.ok) {
      setError('Could not load AI provider status.');
    } else {
      setData(res.data);
    }
    setLoading(false);
  }

  useEffect(() => {
    load();
  }, []);

  if (loading) return <Skeleton rows={4} />;

  const primary = data?.providers?.primary;
  const fallback = data?.providers?.fallback;
  const policies = data?.providers?.policies || {};
  const usage = data?.usage || {};

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Central AI Foundation"
        title="AI Provider & Model Configuration"
        description="All HireFlow AI requests flow through one provider-independent service with schema validation, evidence verification, and fair-share rate limits."
        actions={<Button variant="secondary" icon="refresh" onClick={load}>Refresh Status</Button>}
      />

      {error ? <Alert tone="error">{error}</Alert> : null}

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <StatCard label="Total Requests" value={usage.total_requests ?? 0} hint="Tracked usage records" icon="analytics" />
        <StatCard label="Total Tokens" value={usage.total_tokens ?? 0} hint={`In: ${usage.input_tokens ?? 0} · Out: ${usage.output_tokens ?? 0}`} icon="data_usage" />
        <StatCard label="Minute Quota Left" value={usage.minute_quota_remaining ?? '—'} hint={`Limit: ${policies.rate_limit_per_minute ?? '—'}/min global`} icon="speed" />
        <StatCard label="Daily Quota Left" value={usage.daily_quota_remaining ?? '—'} hint={`Limit: ${policies.daily_request_limit ?? '—'}/day global`} icon="today" />
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {[
          { heading: 'Primary Provider', info: primary },
          { heading: 'Optional Fallback Provider', info: fallback },
        ].map(({ heading, info }) => (
          <Card key={heading}>
            <div className="flex items-start justify-between gap-2 mb-3">
              <div>
                <h2 className="font-display text-[17px] font-semibold text-on-surface m-0">{heading}</h2>
                <p className="font-mono text-[12px] text-on-surface-variant m-0 mt-0.5">{info?.provider || 'Unconfigured'}</p>
              </div>
              <Badge tone={info?.configured ? 'verified' : 'neutral'} dot>
                {info?.configured ? 'Configured' : 'Not Configured'}
              </Badge>
            </div>
            <dl className="grid grid-cols-2 gap-y-2 text-[13px] m-0">
              <dt className="text-on-surface-variant">Model ID</dt>
              <dd className="font-mono font-medium text-on-surface m-0 text-right truncate">{info?.model_id || '—'}</dd>
              <dt className="text-on-surface-variant">Timeout</dt>
              <dd className="font-mono text-on-surface m-0 text-right">{policies.timeout_seconds ?? '—'}s</dd>
              <dt className="text-on-surface-variant">Max Retries</dt>
              <dd className="font-mono text-on-surface m-0 text-right">{policies.max_retries ?? '—'}</dd>
              <dt className="text-on-surface-variant">Cache TTL</dt>
              <dd className="font-mono text-on-surface m-0 text-right">{policies.cache_ttl_seconds ?? '—'}s</dd>
            </dl>
          </Card>
        ))}
      </div>

      <Alert tone="info">
        Portal passwords, cookies, session tokens, and API credentials are blocked from ever entering prompts. AI outputs cannot directly alter verified profile records or authorize submissions.
      </Alert>

      <Card padding="p-0">
        <div className="px-5 py-3.5 border-b border-surface-variant">
          <h2 className="font-display text-[16px] font-semibold text-on-surface m-0">Registered Versioned Prompts</h2>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse text-[13px]">
            <thead className="bg-surface-low border-b border-surface-variant">
              <tr>
                <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Prompt</th>
                <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Version</th>
                <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Fallback</th>
                <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Cacheable</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-surface-variant">
              {(data?.registered_prompts || []).map((p) => (
                <tr key={`${p.name}-${p.version}`}>
                  <td className="px-4 py-2.5 font-mono font-medium text-on-surface">{p.name}</td>
                  <td className="px-4 py-2.5 font-mono text-on-surface-variant">{p.version}</td>
                  <td className="px-4 py-2.5"><Badge tone={p.allow_fallback ? 'verified' : 'neutral'}>{p.allow_fallback ? 'Allowed' : 'Disabled'}</Badge></td>
                  <td className="px-4 py-2.5"><Badge tone={p.cacheable ? 'primary' : 'neutral'}>{p.cacheable ? 'Yes' : 'No'}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>

      {(data?.recent_requests || []).length > 0 ? (
        <Card padding="p-0">
          <div className="px-5 py-3.5 border-b border-surface-variant">
            <h2 className="font-display text-[16px] font-semibold text-on-surface m-0">Recent AI Usage Records</h2>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse text-[13px]">
              <thead className="bg-surface-low border-b border-surface-variant">
                <tr>
                  <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Task</th>
                  <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Provider</th>
                  <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Status</th>
                  <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Tokens</th>
                  <th className="px-4 py-2.5 font-mono text-[11px] uppercase text-on-surface-variant">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-surface-variant">
                {data.recent_requests.map((r) => (
                  <tr key={r.id}>
                    <td className="px-4 py-2.5 font-mono text-on-surface">{r.task_type}</td>
                    <td className="px-4 py-2.5 text-on-surface-variant">{titleCase(r.provider || 'none')}</td>
                    <td className="px-4 py-2.5"><Badge tone={r.status === 'success' ? 'verified' : r.status === 'rate_limited' ? 'warning' : 'error'}>{titleCase(r.status)}</Badge></td>
                    <td className="px-4 py-2.5 font-mono tabular-nums">{r.total_tokens ?? 0}</td>
                    <td className="px-4 py-2.5 text-on-surface-variant">{formatDate(r.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      ) : null}
    </div>
  );
}
