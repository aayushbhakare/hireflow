import React, { useEffect, useState } from 'react';
import { Alert, Badge, Button, Card, Input, Modal, PageHeader, Select, Skeleton, Textarea } from '../components/UI';
import { apiFetch, formatDate, formatError, titleCase } from '../lib/api';

function statusTone(st) {
  if (st === 'connected') return 'verified';
  if (st === 'expired' || st === 'error') return 'error';
  if (st === 'pending_login') return 'warning';
  return 'neutral';
}

export default function PortalsPage() {
  const [catalog, setCatalog] = useState([]);
  const [resumes, setResumes] = useState([]);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState(null);
  const [sessionModal, setSessionModal] = useState(null); // { conn, jsonText }
  const [resumeStateModal, setResumeStateModal] = useState(null); // { conn, state, status, label, matchedId }
  const [portalUrlModal, setPortalUrlModal] = useState(null); // { item, portal_url, custom_label }
  const [busy, setBusy] = useState('');

  async function loadAll() {
    const [portRes, resRes] = await Promise.all([apiFetch('/api/portals/'), apiFetch('/api/resumes/')]);
    setCatalog(Array.isArray(portRes.data) ? portRes.data : []);
    setResumes(Array.isArray(resRes.data) ? resRes.data : resRes.data?.results || []);
    setLoading(false);
  }

  useEffect(() => {
    loadAll();
  }, []);

  async function initiate(item, extra = {}) {
    setBusy(item.key);
    setMsg(null);
    const res = await apiFetch('/api/portals/', { method: 'POST', body: { portal: item.key, ...extra } });
    setBusy('');
    if (!res.ok) {
      setMsg({ tone: 'error', text: formatError(res.data, 'Could not initiate connection.') });
      return;
    }
    setPortalUrlModal(null);
    setMsg({ tone: 'success', text: `${item.name} connection initiated.` });
    await loadAll();
  }

  async function action(connId, suffix, method = 'POST', body = undefined) {
    setBusy(connId + suffix);
    setMsg(null);
    const res = await apiFetch(`/api/portals/${connId}/${suffix}`, { method, body });
    setBusy('');
    if (!res.ok) {
      setMsg({ tone: 'error', text: formatError(res.data, 'Portal action failed.') });
      return;
    }
    setMsg({ tone: 'success', text: res.data?.status_message || 'Portal status updated.' });
    await loadAll();
  }

  async function uploadSession(e) {
    e.preventDefault();
    if (!sessionModal) return;
    let parsed;
    try {
      parsed = JSON.parse(sessionModal.jsonText);
    } catch {
      setMsg({ tone: 'error', text: 'Session payload must be valid JSON containing a cookies array.' });
      return;
    }
    setBusy(sessionModal.conn.id);
    const res = await apiFetch(`/api/portals/${sessionModal.conn.id}/session/`, { method: 'POST', body: parsed });
    setBusy('');
    if (!res.ok) {
      setMsg({ tone: 'error', text: formatError(res.data, 'Failed to store encrypted session.') });
      return;
    }
    setSessionModal(null);
    setMsg({ tone: 'success', text: 'Encrypted session stored. Click Check Health to verify expiry.' });
    await loadAll();
  }

  async function openResumeState(conn) {
    const res = await apiFetch(`/api/portals/${conn.id}/resume-state/`);
    if (!res.ok) {
      setMsg({ tone: 'error', text: formatError(res.data, 'Could not fetch portal resume state.') });
      return;
    }
    setResumeStateModal({
      conn,
      state: res.data,
      status: res.data.status === 'known' ? 'known' : 'unknown',
      label: res.data.portal_resume_label || '',
      matchedId: res.data.matched_library_resume || '',
    });
  }

  async function confirmResumeState(e) {
    e.preventDefault();
    if (!resumeStateModal) return;
    const body =
      resumeStateModal.status === 'unknown'
        ? { status: 'unknown' }
        : {
            status: 'known',
            portal_resume_label: resumeStateModal.label,
            matched_library_resume_id: resumeStateModal.matchedId || null,
          };
    const res = await apiFetch(`/api/portals/${resumeStateModal.conn.id}/resume-state/confirm/`, {
      method: 'POST',
      body,
    });
    if (!res.ok) {
      setMsg({ tone: 'error', text: formatError(res.data, 'Failed to save portal resume confirmation.') });
      return;
    }
    setResumeStateModal(null);
    setMsg({ tone: 'success', text: 'Portal resume confirmation provenance recorded.' });
    await loadAll();
  }

  if (loading) return <Skeleton rows={5} />;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Authorized Integrations"
        title="ATS & Portal Connections"
        description="Manage supported portal connections, encrypted session health, and portal profile resume provenance. HireFlow never stores plaintext portal passwords or bypasses CAPTCHAs."
      />

      {msg ? <Alert tone={msg.tone} onDismiss={() => setMsg(null)}>{msg.text}</Alert> : null}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {catalog.map((item) => {
          const conn = item.connection;
          return (
            <Card key={item.key} className="flex flex-col justify-between gap-4">
              <div className="space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h2 className="font-display text-[18px] font-semibold text-on-surface m-0">{item.name}</h2>
                    <p className="text-[12px] text-on-surface-variant m-0 font-mono">
                      {titleCase(item.integration_status)} · {titleCase(item.auth_method || 'manual')}
                    </p>
                  </div>
                  <Badge tone={conn ? statusTone(conn.status) : 'neutral'} dot>
                    {conn ? titleCase(conn.status) : 'Not connected'}
                  </Badge>
                </div>

                {item.description ? <p className="text-[13px] text-on-surface-variant m-0">{item.description}</p> : null}

                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(item.capabilities || {}).map(([cap, ok]) => (
                    <Badge key={cap} tone={ok ? 'verified' : 'neutral'} mono>
                      {titleCase(cap)}: {ok ? 'Yes' : 'No'}
                    </Badge>
                  ))}
                </div>

                {conn ? (
                  <div className="bg-background border border-surface-variant rounded p-3 text-[12px] space-y-1">
                    <p className="m-0 text-on-surface">{conn.status_message || 'No status message.'}</p>
                    <p className="m-0 text-on-surface-variant font-mono">
                      Session stored: {conn.has_session ? 'Yes (encrypted)' : 'No'} · Checked: {formatDate(conn.last_checked_at)}
                    </p>
                    {conn.portal_url ? <p className="m-0 text-on-surface-variant truncate">URL: {conn.portal_url}</p> : null}
                  </div>
                ) : null}
              </div>

              <div className="pt-3 border-t border-surface-variant flex flex-wrap gap-2">
                {!conn ? (
                  <Button
                    size="sm"
                    loading={busy === item.key}
                    onClick={() =>
                      item.key === 'company_portal'
                        ? setPortalUrlModal({ item, portal_url: '', custom_label: '' })
                        : initiate(item)
                    }
                  >
                    Initiate Connection
                  </Button>
                ) : (
                  <>
                    <Button size="sm" variant="secondary" loading={busy === conn.id + 'check/'} onClick={() => action(conn.id, 'check/')}>
                      Check Health
                    </Button>
                    <Button size="sm" variant="secondary" onClick={() => setSessionModal({ conn, jsonText: '{\n  "cookies": []\n}' })}>
                      Upload Session
                    </Button>
                    <Button size="sm" variant="secondary" onClick={() => openResumeState(conn)}>
                      Resume State
                    </Button>
                    <Button size="sm" variant="secondary" onClick={() => action(conn.id, 'reconnect/')}>
                      Reconnect
                    </Button>
                    <Button size="sm" variant="danger-soft" onClick={() => action(conn.id, 'disconnect/')}>
                      Disconnect
                    </Button>
                  </>
                )}
              </div>
            </Card>
          );
        })}
      </div>

      <Modal
        open={Boolean(portalUrlModal)}
        title="Connect Company Career Portal"
        onClose={() => setPortalUrlModal(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setPortalUrlModal(null)}>Cancel</Button>
            <Button
              onClick={() =>
                initiate(portalUrlModal.item, {
                  portal_url: portalUrlModal.portal_url,
                  custom_label: portalUrlModal.custom_label,
                })
              }
            >
              Connect Portal
            </Button>
          </>
        }
      >
        {portalUrlModal ? (
          <div className="space-y-4">
            <Input
              label="Career Board HTTPS URL *"
              type="url"
              placeholder="https://boards.greenhouse.io/company"
              value={portalUrlModal.portal_url}
              onChange={(e) => setPortalUrlModal({ ...portalUrlModal, portal_url: e.target.value })}
            />
            <Input
              label="Label (optional)"
              placeholder="e.g. Acme Engineering"
              value={portalUrlModal.custom_label}
              onChange={(e) => setPortalUrlModal({ ...portalUrlModal, custom_label: e.target.value })}
            />
          </div>
        ) : null}
      </Modal>

      <Modal
        open={Boolean(sessionModal)}
        title={sessionModal ? `Upload Encrypted Session — ${sessionModal.conn.portal_name}` : ''}
        onClose={() => setSessionModal(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setSessionModal(null)}>Cancel</Button>
            <Button type="submit" form="portal-session-form" loading={Boolean(sessionModal && busy === sessionModal.conn.id)}>
              Encrypt &amp; Store Session
            </Button>
          </>
        }
      >
        <form id="portal-session-form" onSubmit={uploadSession} className="space-y-3">
          <Alert tone="info">
            Cookies are encrypted at rest using Fernet and never returned by APIs. Only cookies matching the portal&apos;s allowed domains are accepted.
          </Alert>
          <Textarea
            label="Session JSON Bundle"
            rows={8}
            className="[&_textarea]:font-mono [&_textarea]:text-[12px]"
            value={sessionModal?.jsonText || ''}
            onChange={(e) => setSessionModal((prev) => ({ ...prev, jsonText: e.target.value }))}
          />
        </form>
      </Modal>

      <Modal
        open={Boolean(resumeStateModal)}
        title={resumeStateModal ? `Portal Resume State — ${resumeStateModal.conn.portal_name}` : ''}
        onClose={() => setResumeStateModal(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setResumeStateModal(null)}>Cancel</Button>
            <Button type="submit" form="portal-resume-form">Save Confirmation</Button>
          </>
        }
      >
        {resumeStateModal ? (
          <form id="portal-resume-form" onSubmit={confirmResumeState} className="space-y-4">
            <div className="bg-background border border-surface-variant rounded p-3 text-[12px] space-y-1">
              <p className="m-0 font-semibold text-on-surface">{resumeStateModal.state.provenance_label || 'Provenance unknown'}</p>
              <p className="m-0 text-on-surface-variant">
                Last confirmed: {resumeStateModal.state.user_confirmed_at ? formatDate(resumeStateModal.state.user_confirmed_at) : 'Never'}
              </p>
            </div>
            <Select
              label="Active Resume Status on Portal"
              value={resumeStateModal.status}
              onChange={(e) => setResumeStateModal({ ...resumeStateModal, status: e.target.value })}
              options={[
                { value: 'unknown', label: 'Unknown (cannot verify)' },
                { value: 'known', label: 'Known (user-confirmed)' },
              ]}
            />
            {resumeStateModal.status === 'known' ? (
              <>
                <Input
                  label="Portal Resume Label / Filename"
                  value={resumeStateModal.label}
                  onChange={(e) => setResumeStateModal({ ...resumeStateModal, label: e.target.value })}
                  placeholder="e.g. Backend_Resume_2026.pdf"
                />
                <Select
                  label="Matches Library Resume (optional)"
                  value={resumeStateModal.matchedId}
                  onChange={(e) => setResumeStateModal({ ...resumeStateModal, matchedId: e.target.value })}
                  options={[
                    { value: '', label: 'None / different file' },
                    ...resumes.map((r) => ({ value: r.id, label: r.title })),
                  ]}
                />
              </>
            ) : null}
          </form>
        ) : null}
      </Modal>
    </div>
  );
}
