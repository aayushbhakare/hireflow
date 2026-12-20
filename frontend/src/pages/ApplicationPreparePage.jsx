import React, { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Icon,
  Input,
  PageHeader,
  Select,
  Skeleton,
  Textarea,
} from '../components/UI';
import { apiJson as apiFetch, formatDate, formatError, safeExternalUrl, titleCase } from '../lib/api';

function execTone(status) {
  if (status === 'confirmed' || status === 'ready') return 'verified';
  if (status === 'failed' || status === 'blocked') return 'error';
  if (status === 'uncertain' || status === 'awaiting_authorization' || status === 'pending_approval') return 'warning';
  return 'primary';
}

export default function ApplicationPreparePage() {
  const { jobId } = useParams();
  const [prep, setPrep] = useState(null);
  const [tab, setTab] = useState('prepare');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [alert, setAlert] = useState(null);

  const [newQuestion, setNewQuestion] = useState('');
  const [answerDrafts, setAnswerDrafts] = useState({});
  const [fieldDrafts, setFieldDrafts] = useState({});
  const [sensitiveAck, setSensitiveAck] = useState(false);
  const [resolveRef, setResolveRef] = useState('');
  const [resolveNotes, setResolveNotes] = useState('');
  const [skipReason, setSkipReason] = useState('');

  const hydrateDrafts = (p) => {
    const ad = {};
    (p?.answers || []).forEach((a) => {
      ad[a.id] = a.edited_answer ?? a.draft_answer ?? '';
    });
    setAnswerDrafts(ad);
    const fd = {};
    (p?.field_mappings || []).forEach((f) => {
      fd[f.field_key] = f.display_value ?? '';
    });
    setFieldDrafts(fd);
  };

  const loadPrep = useCallback(
    async (quiet = false) => {
      if (!quiet) setLoading(true);
      try {
        const data = await apiFetch(`/api/jobs/${jobId}/application-preparation/`);
        setPrep(data);
        if (!quiet) hydrateDrafts(data);
      } catch (err) {
        if (err.status === 404) {
          setPrep(null);
        } else if (!quiet) {
          setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Unable to load application preparation.') });
        }
      } finally {
        if (!quiet) setLoading(false);
      }
    },
    [jobId]
  );

  useEffect(() => {
    loadPrep();
  }, [loadPrep]);

  // Poll while processing/executing
  useEffect(() => {
    const pPending = prep && (prep.status === 'processing' || prep.status === 'pending');
    const ePending =
      prep?.execution_preview &&
      ['queued', 'executing', 'verifying'].includes(prep.execution_preview.status);
    if (!pPending && !ePending) return undefined;
    const t = setInterval(() => loadPrep(true), 3000);
    return () => clearInterval(t);
  }, [prep, loadPrep]);

  const handlePrepare = async (refresh = false, useAi = false) => {
    setBusy(true);
    setAlert(null);
    try {
      const data = await apiFetch(`/api/jobs/${jobId}/prepare-application/`, {
        method: 'POST',
        body: JSON.stringify({ refresh, use_ai_answers: useAi }),
      });
      setPrep(data);
      hydrateDrafts(data);
      setAlert({ tone: 'success', text: 'Application preparation updated.' });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not prepare application.') });
    } finally {
      setBusy(false);
    }
  };

  const patchPrep = async (body, okMsg) => {
    if (!prep) return;
    setBusy(true);
    setAlert(null);
    try {
      const data = await apiFetch(`/api/application-preparations/${prep.id}/`, {
        method: 'PATCH',
        body: JSON.stringify(body),
      });
      setPrep(data);
      hydrateDrafts(data);
      if (okMsg) setAlert({ tone: 'success', text: okMsg });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Update failed.') });
    } finally {
      setBusy(false);
    }
  };

  const handleRegenerateAnswer = async (answerId) => {
    if (!prep) return;
    setBusy(true);
    try {
      await apiFetch(`/api/application-preparations/${prep.id}/answers/${answerId}/regenerate/`, {
        method: 'POST',
        body: JSON.stringify({ use_ai: true }),
      });
      await loadPrep();
      setAlert({ tone: 'info', text: 'Answer regenerated. Review before approving.' });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not regenerate answer.') });
    } finally {
      setBusy(false);
    }
  };

  const handleTailoredAction = async (tailoredId, action) => {
    setBusy(true);
    try {
      await apiFetch(`/api/tailored-resumes/${tailoredId}/${action}/`, { method: 'POST' });
      await loadPrep();
      setAlert({ tone: 'success', text: `Tailored resume ${action}d.` });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, `Could not ${action} tailored resume.`) });
    } finally {
      setBusy(false);
    }
  };

  const handleCreateTailored = async () => {
    setBusy(true);
    try {
      await apiFetch(`/api/jobs/${jobId}/tailored-resume/`, {
        method: 'POST',
        body: JSON.stringify({ use_ai: true, refresh: true }),
      });
      await loadPrep();
      setAlert({ tone: 'success', text: 'Tailored resume draft created.' });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not create tailored resume.') });
    } finally {
      setBusy(false);
    }
  };

  const handleExecutionAction = async (endpoint, body, okMsg) => {
    if (!prep) return;
    setBusy(true);
    setAlert(null);
    try {
      await apiFetch(`/api/application-preparations/${prep.id}/execution/${endpoint}`, {
        method: 'POST',
        body: JSON.stringify(body),
      });
      await loadPrep(true);
      setAlert({ tone: 'success', text: okMsg });
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Execution action failed.') });
    } finally {
      setBusy(false);
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-24" />
        <Skeleton className="h-72" />
      </div>
    );
  }

  const job = prep?.job_detail;
  const ex = prep?.execution_preview;
  const tailored = prep?.tailored_resume_detail;
  const targetUrl = safeExternalUrl(ex?.target_url || job?.application_url || job?.canonical_url);

  return (
    <div className="space-y-6">
      <PageHeader
        title={job?.title || 'Application Preparation'}
        description={
          job
            ? `${job.company_name || 'Unknown company'} · ${job.location || 'Unknown location'} (Filter only)`
            : 'Review resume selection, answers, individual sensitive declarations, and execution authorization.'
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Link
              to="/jobs/discover"
              className="inline-flex items-center gap-1 rounded-[6px] border border-outline-variant bg-white px-3 py-2 text-xs font-medium text-on-surface hover:bg-surface-low"
            >
              <Icon name="arrow_back" className="text-[15px]" />
              Back to Discover
            </Link>
            <Button size="sm" icon="refresh" loading={busy} onClick={() => handlePrepare(true, true)}>
              {prep ? 'Refresh Preparation' : 'Start Preparation'}
            </Button>
          </div>
        }
      />

      {alert && (
        <Alert tone={alert.tone} onDismiss={() => setAlert(null)}>
          {alert.text}
        </Alert>
      )}

      {!prep ? (
        <EmptyState
          icon="fact_check"
          title="No preparation package yet"
          description="Generate an application preparation package to recommend a resume, map fields, draft answers, and validate readiness."
          action={
            <Button icon="auto_awesome" loading={busy} onClick={() => handlePrepare(false, true)}>
              Prepare Application
            </Button>
          }
        />
      ) : (
        <>
          {/* Tabs */}
          <div className="flex flex-wrap gap-2 border-b border-outline-variant">
            <button
              type="button"
              onClick={() => setTab('prepare')}
              className={`border-b-2 px-4 py-2 text-sm font-medium transition ${
                tab === 'prepare' ? 'border-primary text-primary' : 'border-transparent text-on-surface-variant hover:text-on-surface'
              }`}
            >
              Preparation &amp; Approvals
            </button>
            <button
              type="button"
              onClick={() => setTab('submit')}
              className={`border-b-2 px-4 py-2 text-sm font-medium transition ${
                tab === 'submit' ? 'border-primary text-primary' : 'border-transparent text-on-surface-variant hover:text-on-surface'
              }`}
            >
              Authorization &amp; Submission
            </button>
          </div>

          {prep.blockers?.length > 0 && (
            <Alert tone="warning">
              <strong>Readiness blockers:</strong>
              <ul className="mt-1 list-disc pl-5 text-xs">
                {prep.blockers.map((b, i) => (
                  <li key={i}>{typeof b === 'string' ? b : b.message || b.reason || JSON.stringify(b)}</li>
                ))}
              </ul>
            </Alert>
          )}

          {tab === 'prepare' && (
            <div className="space-y-5">
              {/* Resume selection */}
              <Card className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="font-display text-base font-semibold text-on-surface">Selected Resume</h2>
                  <Badge tone={execTone(prep.effective_status)}>{titleCase(prep.effective_status)}</Badge>
                </div>

                <div className="grid gap-4 md:grid-cols-2">
                  <Select
                    label="Active Resume from Library"
                    value={prep.selected_resume_id || ''}
                    onChange={(e) =>
                      patchPrep({ selected_resume_id: e.target.value || null }, 'Selected resume updated.')
                    }
                    options={[
                      { value: '', label: 'Select a completed resume...' },
                      ...(prep.available_resumes || []).map((r) => ({
                        value: r.id,
                        label: `${r.title}${r.is_preferred ? ' (Default)' : ''} — ${titleCase(r.processing_status)}`,
                      })),
                    ]}
                  />
                  <div className="flex flex-wrap items-end gap-2">
                    <Button variant="secondary" icon="tune" loading={busy} onClick={handleCreateTailored}>
                      Create Tailored Draft
                    </Button>
                    {tailored && (
                      <a
                        href={`/api/tailored-resumes/${tailored.id}/download/`}
                        className="inline-flex items-center gap-1.5 rounded-[6px] border border-outline-variant px-3 py-2 text-xs font-medium text-on-surface hover:bg-surface-low"
                      >
                        <Icon name="download" className="text-[15px]" />
                        Export Tailored
                      </a>
                    )}
                  </div>
                </div>

                {prep.recommendation_detail?.recommendation_explanation && (
                  <p className="rounded-[6px] bg-surface-low p-3 text-xs text-on-surface">
                    {prep.recommendation_detail.recommendation_explanation}
                  </p>
                )}

                {tailored && (
                  <div className="rounded-[6px] border border-outline-variant p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="text-xs font-semibold text-on-surface">
                          Tailored v{tailored.version_number}: {tailored.proposed_title}
                        </span>
                        <div className="mt-1 flex gap-2">
                          <Badge tone={tailored.approval_valid ? 'verified' : 'warning'}>
                            {tailored.approval_valid ? 'Approved' : titleCase(tailored.status)}
                          </Badge>
                        </div>
                      </div>
                      <div className="flex gap-2">
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => handleTailoredAction(tailored.id, 'approve')}
                        >
                          Approve
                        </Button>
                        <Button
                          size="sm"
                          variant="danger"
                          onClick={() => handleTailoredAction(tailored.id, 'reject')}
                        >
                          Reject
                        </Button>
                      </div>
                    </div>
                  </div>
                )}
              </Card>

              {/* Field Mappings */}
              <Card className="space-y-3">
                <h2 className="font-display text-base font-semibold text-on-surface">Application Field Mappings</h2>
                {(prep.field_mappings || []).length === 0 ? (
                  <p className="text-xs text-on-surface-variant">No field mappings generated.</p>
                ) : (
                  <div className="space-y-2.5">
                    {prep.field_mappings.map((f) => (
                      <div key={f.field_key} className="grid gap-2 rounded-[6px] border border-outline-variant p-3 md:grid-cols-12 md:items-center">
                        <div className="md:col-span-3">
                          <div className="text-xs font-semibold text-on-surface">{f.field_label || titleCase(f.field_key)}</div>
                          {f.is_sensitive && <Badge tone="warning">Sensitive</Badge>}
                        </div>
                        <div className="md:col-span-6">
                          <Input
                            value={fieldDrafts[f.field_key] ?? ''}
                            onChange={(e) =>
                              setFieldDrafts((prev) => ({ ...prev, [f.field_key]: e.target.value }))
                            }
                          />
                        </div>
                        <div className="flex items-center justify-end gap-2 md:col-span-3">
                          <Button
                            size="sm"
                            variant={f.is_approved ? 'secondary' : 'primary'}
                            onClick={() =>
                              patchPrep(
                                {
                                  field_updates: [
                                    {
                                      field_key: f.field_key,
                                      display_value: fieldDrafts[f.field_key] ?? '',
                                      is_approved: true,
                                    },
                                  ],
                                },
                                `Approved ${titleCase(f.field_key)}.`
                              )
                            }
                          >
                            {f.is_approved ? 'Re-approve' : 'Approve'}
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>

              {/* Answers & Sensitive Declarations */}
              <Card className="space-y-4">
                <h2 className="font-display text-base font-semibold text-on-surface">
                  Answers &amp; Individual Sensitive Declarations
                </h2>
                <p className="text-xs text-on-surface-variant">
                  Every requested sensitive declaration must be reviewed and approved individually. Editing an
                  approved answer automatically invalidates its approval and content hash.
                </p>

                <div className="space-y-3">
                  {(prep.answers || []).map((a) => (
                    <div key={a.id} className="space-y-2 rounded-[6px] border border-outline-variant p-3">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <p className="text-sm font-medium text-on-surface">{a.question_text}</p>
                          <div className="mt-1 flex flex-wrap gap-1.5">
                            <Badge tone="neutral">{titleCase(a.question_category)}</Badge>
                            {a.is_sensitive && <Badge tone="warning">Sensitive Declaration</Badge>}
                            <Badge tone={a.is_approved ? 'verified' : 'warning'}>
                              {a.is_approved ? 'Approved' : 'Approval Needed'}
                            </Badge>
                          </div>
                        </div>
                        <Button
                          size="sm"
                          variant="secondary"
                          icon="auto_awesome"
                          onClick={() => handleRegenerateAnswer(a.id)}
                        >
                          Regenerate
                        </Button>
                      </div>
                      <Textarea
                        rows={2}
                        value={answerDrafts[a.id] ?? ''}
                        onChange={(e) => setAnswerDrafts((prev) => ({ ...prev, [a.id]: e.target.value }))}
                      />
                      <div className="flex flex-wrap justify-end gap-2">
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() =>
                            patchPrep(
                              {
                                answer_updates: [
                                  {
                                    id: a.id,
                                    edited_answer: answerDrafts[a.id] ?? '',
                                    is_approved: false,
                                  },
                                ],
                              },
                              'Draft saved (approval reset).'
                            )
                          }
                        >
                          Save Draft
                        </Button>
                        <Button
                          size="sm"
                          onClick={() =>
                            patchPrep(
                              {
                                answer_updates: [
                                  {
                                    id: a.id,
                                    edited_answer: answerDrafts[a.id] ?? '',
                                    is_approved: true,
                                  },
                                ],
                              },
                              'Answer approved individually.'
                            )
                          }
                        >
                          Approve This Answer
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>

                {/* Add custom question */}
                <div className="flex flex-col gap-2 border-t border-surface-variant pt-3 sm:flex-row sm:items-end">
                  <div className="flex-1">
                    <Input
                      label="Add Custom Application Question"
                      placeholder="e.g. Are you comfortable with on-call rotations?"
                      value={newQuestion}
                      onChange={(e) => setNewQuestion(e.target.value)}
                    />
                  </div>
                  <Button
                    variant="secondary"
                    disabled={newQuestion.trim().length < 5}
                    onClick={() => {
                      const q = newQuestion.trim();
                      setNewQuestion('');
                      patchPrep({ new_question: { question_text: q, use_ai: false } }, 'Question added.');
                    }}
                  >
                    Add Question
                  </Button>
                </div>
              </Card>
            </div>
          )}

          {tab === 'submit' && (
            <div className="space-y-5">
              <Card className="space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-2 border-b border-surface-variant pb-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <h2 className="font-display text-base font-semibold text-on-surface">
                        Execution &amp; Content-Hash Authorization
                      </h2>
                      {ex?.status && <Badge tone={execTone(ex.status)}>{titleCase(ex.status)}</Badge>}
                    </div>
                    <p className="mt-1 text-xs text-on-surface-variant">
                      Destination: {titleCase(ex?.destination_connector || 'unknown')} ({titleCase(ex?.support_level || 'unknown')})
                      {targetUrl && (
                        <>
                          {' · '}
                          <a href={targetUrl} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline">
                            Open Destination
                          </a>
                        </>
                      )}
                    </p>
                  </div>
                  <Badge tone={ex?.authorization_valid ? 'verified' : 'warning'}>
                    {ex?.authorization_valid ? 'Hash Authorized' : 'Not Authorized'}
                  </Badge>
                </div>

                <div className="rounded-[6px] border border-outline-variant bg-surface-low p-3 font-mono text-xs text-on-surface break-all">
                  <div>Current SHA-256 Hash: {ex?.current_payload_hash || '—'}</div>
                  <div className="mt-1">Authorized Hash: {ex?.authorized_payload_hash || '—'}</div>
                  {ex?.executed_at && <div className="mt-1">Executed: {formatDate(ex.executed_at)}</div>}
                  {ex?.confirmation_reference && (
                    <div className="mt-1 text-verified">Confirmation Ref: {ex.confirmation_reference}</div>
                  )}
                </div>

                {ex?.failure_message && <Alert tone="error">{ex.failure_message}</Alert>}
                {ex?.intervention_reason && <Alert tone="warning">{ex.intervention_reason}</Alert>}

                {ex?.requires_sensitive_ack && (
                  <label className="flex items-start gap-2 rounded-[6px] border border-warning/30 bg-warning/5 p-3 text-xs text-on-surface">
                    <input
                      type="checkbox"
                      checked={sensitiveAck}
                      onChange={(e) => setSensitiveAck(e.target.checked)}
                      className="mt-0.5 h-4 w-4 rounded border-outline-variant text-primary"
                    />
                    <span>
                      I confirm every requested sensitive declaration above has been individually approved and matches
                      the exact payload hash shown here.
                    </span>
                  </label>
                )}

                <div className="flex flex-wrap gap-2">
                  <Button
                    icon="verified_user"
                    loading={busy}
                    onClick={() =>
                      handleExecutionAction(
                        'authorize/',
                        {
                          expected_content_hash: ex?.current_payload_hash || '',
                          sensitive_acknowledged: sensitiveAck,
                        },
                        'Single-use SHA-256 authorization granted.'
                      )
                    }
                  >
                    Authorize Exact Payload
                  </Button>
                  <Button
                    icon="send"
                    disabled={!ex?.authorization_valid || ex?.retry_blocked}
                    loading={busy}
                    onClick={() =>
                      handleExecutionAction(
                        'start/',
                        { expected_content_hash: ex?.current_payload_hash || '' },
                        'Execution queued in isolated browser worker.'
                      )
                    }
                  >
                    Start Submission
                  </Button>
                </div>

                <div className="flex flex-col gap-2 border-t border-surface-variant pt-4 sm:flex-row sm:items-end">
                  <div className="flex-1">
                    <Input
                      label="Skip Reason (optional)"
                      placeholder="e.g. Role no longer aligned"
                      value={skipReason}
                      onChange={(e) => setSkipReason(e.target.value)}
                    />
                  </div>
                  <Button
                    variant="secondary"
                    loading={busy}
                    onClick={() =>
                      handleExecutionAction('skip/', { reason: skipReason }, 'Application skipped.')
                    }
                  >
                    Skip Application
                  </Button>
                </div>
              </Card>

              {/* Uncertain resolution */}
              {ex?.status === 'uncertain' && (
                <Card className="space-y-3 border-warning/40">
                  <h3 className="font-display text-sm font-semibold text-on-surface">
                    Resolve Uncertain Submission
                  </h3>
                  <p className="text-xs text-on-surface-variant">
                    Automatic retries are blocked because submission may have reached the destination. Inspect the
                    portal first, then confirm the true outcome below.
                  </p>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <Input
                      label="Confirmation Reference (optional)"
                      value={resolveRef}
                      onChange={(e) => setResolveRef(e.target.value)}
                    />
                    <Input
                      label="Notes (optional)"
                      value={resolveNotes}
                      onChange={(e) => setResolveNotes(e.target.value)}
                    />
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      onClick={() =>
                        handleExecutionAction(
                          'resolve-uncertain/',
                          {
                            action: 'confirm_submitted',
                            confirmation_reference: resolveRef,
                            notes: resolveNotes,
                          },
                          'Marked confirmed.'
                        )
                      }
                    >
                      Confirm Submitted
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        handleExecutionAction(
                          'resolve-uncertain/',
                          { action: 'allow_retry', notes: resolveNotes },
                          'Retry unlocked.'
                        )
                      }
                    >
                      Allow Retry (Verified Not Sent)
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() =>
                        handleExecutionAction(
                          'resolve-uncertain/',
                          { action: 'mark_skipped', notes: resolveNotes },
                          'Marked skipped.'
                        )
                      }
                    >
                      Mark Skipped
                    </Button>
                  </div>
                </Card>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
