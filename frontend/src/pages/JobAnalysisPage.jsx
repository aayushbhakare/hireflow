import React, { useEffect, useState } from 'react';
import { Alert, Badge, Button, Card, EmptyState, Input, PageHeader, Skeleton, Textarea } from '../components/UI';
import { apiFetch, formatDate, formatError, titleCase } from '../lib/api';

function renderItemList(items, label) {
  if (!Array.isArray(items) || items.length === 0) {
    return <p className="text-[12px] text-on-surface-variant m-0">None identified in description.</p>;
  }
  return (
    <ul className="space-y-2 m-0 p-0 list-none">
      {items.map((item, idx) => {
        const text = typeof item === 'string' ? item : item.name || item.text || item.requirement || JSON.stringify(item);
        const evidence = typeof item === 'object' && item?.evidence ? item.evidence : '';
        return (
          <li key={`${label}-${idx}`} className="bg-background border border-surface-variant rounded p-2.5 text-[13px]">
            <p className="m-0 text-on-surface font-medium">{text}</p>
            {evidence ? <p className="m-0 mt-1 text-[12px] text-on-surface-variant font-mono">Evidence: &ldquo;{evidence}&rdquo;</p> : null}
          </li>
        );
      })}
    </ul>
  );
}

export default function JobAnalysisPage() {
  const [analyses, setAnalyses] = useState([]);
  const [selected, setSelected] = useState(null);
  const [rawDescription, setRawDescription] = useState('');
  const [titleHint, setTitleHint] = useState('');
  const [companyHint, setCompanyHint] = useState('');
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [msg, setMsg] = useState(null);

  async function loadList(keepId) {
    const res = await apiFetch('/api/jobs/analyses/');
    const list = Array.isArray(res.data) ? res.data : res.data?.results || [];
    setAnalyses(list);
    if (keepId) {
      const found = list.find((x) => x.id === keepId);
      if (found) setSelected(found);
    } else if (!selected && list.length) {
      setSelected(list[0]);
    }
    setLoading(false);
  }

  useEffect(() => {
    loadList();
  }, []);

  useEffect(() => {
    const active = analyses.some((a) => a.status === 'pending' || a.status === 'processing');
    if (!active) return undefined;
    const id = setInterval(() => loadList(selected?.id), 3000);
    return () => clearInterval(id);
  }, [analyses, selected?.id]);

  async function handleAnalyze(e) {
    e.preventDefault();
    setMsg(null);
    setSubmitting(true);
    try {
      const res = await apiFetch('/api/jobs/analyses/', {
        method: 'POST',
        body: { raw_description: rawDescription, title_hint: titleHint, company_hint: companyHint },
      });
      if (!res.ok) {
        setMsg({ tone: 'error', text: formatError(res.data, 'Failed to submit job description.') });
        return;
      }
      setRawDescription('');
      setTitleHint('');
      setCompanyHint('');
      setSelected(res.data);
      setMsg({ tone: 'success', text: 'Job description queued for structured analysis.' });
      await loadList(res.data?.id);
    } finally {
      setSubmitting(false);
    }
  }

  async function retryAnalysis(id) {
    const res = await apiFetch(`/api/jobs/analyses/${id}/retry/`, { method: 'POST' });
    if (!res.ok) setMsg({ tone: 'error', text: formatError(res.data, 'Retry failed.') });
    else await loadList(id);
  }

  async function deleteAnalysis(id) {
    const res = await apiFetch(`/api/jobs/analyses/${id}/`, { method: 'DELETE' });
    if (!res.ok) setMsg({ tone: 'error', text: formatError(res.data, 'Delete failed.') });
    else {
      if (selected?.id === id) setSelected(null);
      await loadList();
    }
  }

  if (loading) return <Skeleton rows={4} />;

  const sd = selected?.structured_data || {};
  const tech = sd.technical_requirements || {};
  const other = sd.other_requirements || {};
  const jobInfo = sd.job_info || {};

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Evidence-Verified Parsing"
        title="Job Description Analysis"
        description="Paste a job description to extract mandatory, preferred, informational, and unknown requirements with verified source quotations."
      />

      {msg ? <Alert tone={msg.tone} onDismiss={() => setMsg(null)}>{msg.text}</Alert> : null}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Paste JD Form + Saved Analyses */}
        <div className="lg:col-span-5 space-y-4">
          <Card>
            <h2 className="font-display text-[17px] font-semibold text-on-surface m-0 mb-3">Paste Description</h2>
            <form onSubmit={handleAnalyze} className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <Input label="Title Hint (optional)" value={titleHint} onChange={(e) => setTitleHint(e.target.value)} />
                <Input label="Company Hint (optional)" value={companyHint} onChange={(e) => setCompanyHint(e.target.value)} />
              </div>
              <Textarea
                label="Raw Job Description *"
                required
                rows={7}
                value={rawDescription}
                onChange={(e) => setRawDescription(e.target.value)}
                placeholder="Paste the complete job description text here..."
              />
              <Button type="submit" loading={submitting} icon="analytics" className="w-full">
                Analyze Job Description
              </Button>
            </form>
          </Card>

          <Card padding="p-0">
            <div className="px-4 py-3 border-b border-surface-variant flex items-center justify-between">
              <h2 className="font-display text-[15px] font-semibold text-on-surface m-0">Saved JD Analyses ({analyses.length})</h2>
            </div>
            {analyses.length === 0 ? (
              <div className="p-4 text-[13px] text-on-surface-variant">No analyses submitted yet.</div>
            ) : (
              <div className="divide-y divide-surface-variant max-h-[380px] overflow-y-auto">
                {analyses.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    onClick={() => setSelected(a)}
                    className={`w-full text-left px-4 py-3 hover:bg-surface-low transition-colors ${
                      selected?.id === a.id ? 'bg-surface-low border-l-2 border-primary' : ''
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <span className="text-[13px] font-semibold text-on-surface truncate">
                        {a.title_hint || jobInfo?.job_title || 'Untitled JD'}
                      </span>
                      <Badge tone={a.status === 'completed' ? 'verified' : a.status === 'failed' ? 'error' : 'warning'}>
                        {titleCase(a.status)}
                      </Badge>
                    </div>
                    <p className="text-[12px] text-on-surface-variant m-0 mt-0.5">
                      {a.company_hint || 'Unknown company'} · {formatDate(a.created_at)}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </Card>
        </div>

        {/* Structured Result */}
        <div className="lg:col-span-7">
          {!selected ? (
            <EmptyState
              icon="fact_check"
              title="Select or submit a job description"
              description="Structured mandatory vs preferred requirements and evidence warnings appear here."
            />
          ) : (
            <Card className="space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-surface-variant pb-3">
                <div>
                  <h2 className="font-display text-[19px] font-bold text-on-surface m-0">
                    {jobInfo.job_title || selected.title_hint || 'Job Description Result'}
                  </h2>
                  <p className="text-[13px] text-on-surface-variant m-0">
                    {jobInfo.company_name || selected.company_hint || 'Unknown company'} · {titleCase(selected.status)}
                  </p>
                </div>
                <div className="flex gap-2">
                  {selected.status === 'failed' ? (
                    <Button size="sm" variant="secondary" onClick={() => retryAnalysis(selected.id)}>Retry</Button>
                  ) : null}
                  <Button size="sm" variant="danger-soft" onClick={() => deleteAnalysis(selected.id)}>Delete</Button>
                </div>
              </div>

              {selected.error_message ? <Alert tone="error">{selected.error_message}</Alert> : null}

              {(selected.evidence_warnings || []).length > 0 ? (
                <Alert tone="warning" title="Evidence verification warnings">
                  {selected.evidence_warnings.length} unsupported quotation(s) were scrubbed or flagged against the source text.
                </Alert>
              ) : null}

              {selected.status === 'completed' ? (
                <div className="space-y-4">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[13px]">
                    <div className="bg-background border border-surface-variant rounded p-3">
                      <span className="font-mono text-[11px] uppercase text-on-surface-variant block">Salary</span>
                      <span className="font-medium text-on-surface">{jobInfo.salary_range?.text || 'Unknown'}</span>
                    </div>
                    <div className="bg-background border border-surface-variant rounded p-3">
                      <span className="font-mono text-[11px] uppercase text-on-surface-variant block">Experience</span>
                      <span className="font-medium text-on-surface">{jobInfo.experience_requirement?.summary || 'Unknown'}</span>
                    </div>
                  </div>
                  <div>
                    <h3 className="font-display text-[15px] font-semibold text-on-surface mb-2">Mandatory Requirements</h3>
                    {renderItemList(
                      [
                        ...(tech.programming_languages || []).filter((x) => x.classification === 'mandatory'),
                        ...(tech.frameworks || []).filter((x) => x.classification === 'mandatory'),
                        ...(tech.databases || []).filter((x) => x.classification === 'mandatory'),
                        ...(tech.required_skills || []),
                        ...(other.required_qualifications || []),
                      ],
                      'mand'
                    )}
                  </div>
                  <div>
                    <h3 className="font-display text-[15px] font-semibold text-on-surface mb-2">Preferred</h3>
                    {renderItemList([...(tech.preferred_skills || []), ...(other.preferred_qualifications || [])], 'pref')}
                  </div>
                  <div>
                    <h3 className="font-display text-[15px] font-semibold text-on-surface mb-2">Responsibilities</h3>
                    {renderItemList(other.responsibilities || [], 'resp')}
                  </div>
                  <div>
                    <h3 className="font-display text-[15px] font-semibold text-on-surface mb-2">Unknown Information</h3>
                    {renderItemList(sd.unknown_fields || [], 'unk')}
                  </div>
                </div>
              ) : (
                <p className="text-[13px] text-on-surface-variant m-0">Analysis is currently {selected.status}. This page polls automatically.</p>
              )}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
