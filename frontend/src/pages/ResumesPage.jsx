import React, { useCallback, useEffect, useRef, useState } from 'react';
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
  Skeleton,
  Textarea,
} from '../components/UI';
import { apiJson as apiFetch, formatDate, formatError, formatFileSize, titleCase } from '../lib/api';

const PERSONAL_LABELS = {
  full_name: 'Full Name',
  phone: 'Phone',
  contact_email: 'Contact Email',
  city: 'City',
  linkedin_url: 'LinkedIn URL',
  github_url: 'GitHub URL',
  summary: 'Professional Summary',
};

const SECTION_LABELS = {
  education: 'Education',
  technical_skills: 'Technical Skills',
  non_technical_skills: 'Non-Technical Skills',
  experience: 'Work Experience',
  internships: 'Internships',
  projects: 'Projects',
  certifications: 'Certifications',
  languages: 'Languages',
};

const SIMPLE_LIST_SECTIONS = new Set(['technical_skills', 'non_technical_skills', 'languages']);

function statusTone(status) {
  if (status === 'completed') return 'verified';
  if (status === 'failed') return 'error';
  if (status === 'pending' || status === 'processing' || status === 'stale') return 'warning';
  return 'neutral';
}

function toEditableText(section, items) {
  if (!Array.isArray(items)) return '';
  if (SIMPLE_LIST_SECTIONS.has(section)) {
    return items
      .map((item) => (typeof item === 'string' ? item : item?.name || ''))
      .filter(Boolean)
      .join(', ');
  }
  return JSON.stringify(items, null, 2);
}

function normalizeSectionList(section, raw) {
  const trimmed = raw.trim();
  if (!trimmed) return [];
  if (SIMPLE_LIST_SECTIONS.has(section)) {
    return trimmed
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
  }
  return JSON.parse(trimmed);
}

function renderListItems(items) {
  if (!Array.isArray(items) || items.length === 0) {
    return <p className="text-xs text-outline">None identified.</p>;
  }
  return (
    <ul className="space-y-1.5 text-sm text-on-surface">
      {items.map((item, idx) => {
        if (typeof item === 'string') {
          return (
            <li key={idx} className="rounded border border-surface-variant bg-surface-low px-2.5 py-1.5 text-xs">
              {item}
            </li>
          );
        }
        const label =
          item?.name ||
          item?.skill ||
          item?.title ||
          item?.role ||
          item?.degree ||
          item?.certification ||
          item?.summary ||
          item?.item ||
          item?.observation ||
          JSON.stringify(item);
        const detail = item?.evidence || item?.quote || item?.context || item?.description || '';
        return (
          <li key={idx} className="rounded border border-surface-variant bg-surface-low px-2.5 py-2 text-xs">
            <div className="font-medium text-on-surface">{label}</div>
            {detail && <div className="mt-1 text-on-surface-variant">{detail}</div>}
          </li>
        );
      })}
    </ul>
  );
}

export default function ResumesPage() {
  const [resumes, setResumes] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [detail, setDetail] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [activeTab, setActiveTab] = useState('extraction');
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [alert, setAlert] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadForm, setUploadForm] = useState({ title: '', is_preferred: false, file: null });
  const [renameOpen, setRenameOpen] = useState(false);
  const [renameTitle, setRenameTitle] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(null);

  // Editable extraction review state
  const [reviewPersonal, setReviewPersonal] = useState({});
  const [reviewSummary, setReviewSummary] = useState('');
  const [reviewSections, setReviewSections] = useState({});
  const [savingReview, setSavingReview] = useState(false);

  // Explicit profile confirmation state
  const [selectedPersonal, setSelectedPersonal] = useState([]);
  const [selectedSections, setSelectedSections] = useState([]);
  const [overwriteExisting, setOverwriteExisting] = useState(false);
  const [confirmingProfile, setConfirmingProfile] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);

  const fileInputRef = useRef(null);

  const loadList = useCallback(async (keepId) => {
    try {
      const data = await apiFetch('/api/resumes/');
      const items = Array.isArray(data) ? data : data?.results || [];
      setResumes(items);
      const nextId = keepId && items.some((r) => r.id === keepId) ? keepId : items[0]?.id || null;
      setSelectedId(nextId);
      return items;
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Unable to load resumes.') });
      return [];
    } finally {
      setLoading(false);
    }
  }, []);

  const hydrateReview = (extraction) => {
    const src = extraction?.reviewed_data || extraction?.extracted_data || {};
    setReviewPersonal({
      full_name: src.personal?.full_name || '',
      phone: src.personal?.phone || '',
      contact_email: src.personal?.contact_email || '',
      city: src.personal?.city || '',
      linkedin_url: src.personal?.linkedin_url || '',
      github_url: src.personal?.github_url || '',
    });
    setReviewSummary(src.summary || '');
    const sec = {};
    Object.keys(SECTION_LABELS).forEach((k) => {
      sec[k] = toEditableText(k, src[k]);
    });
    setReviewSections(sec);
    setSelectedPersonal([]);
    setSelectedSections([]);
    setOverwriteExisting(false);
  };

  const loadDetail = useCallback(async (id, quiet = false) => {
    if (!id) {
      setDetail(null);
      setAnalysis(null);
      return;
    }
    if (!quiet) setDetailLoading(true);
    try {
      const [resumeData, analysisData] = await Promise.all([
        apiFetch(`/api/resumes/${id}/`),
        apiFetch(`/api/resumes/${id}/analysis/`).catch(() => null),
      ]);
      setDetail(resumeData);
      if (!quiet) hydrateReview(resumeData?.extraction);
      setAnalysis(analysisData && !analysisData.detail ? analysisData : null);
    } catch (err) {
      if (!quiet) setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Unable to load resume details.') });
    } finally {
      if (!quiet) setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    loadList();
  }, [loadList]);

  useEffect(() => {
    if (selectedId) {
      loadDetail(selectedId);
    } else {
      setDetail(null);
      setAnalysis(null);
    }
  }, [selectedId, loadDetail]);

  // Poll while parsing or AI analysis is in flight
  useEffect(() => {
    const resumePending =
      detail && (detail.processing_status === 'pending' || detail.processing_status === 'processing');
    const aiPending = analysis && (analysis.status === 'pending' || analysis.status === 'processing');
    if (!selectedId || (!resumePending && !aiPending)) return undefined;
    const timer = setInterval(() => {
      loadDetail(selectedId, true);
      loadList(selectedId);
    }, 3000);
    return () => clearInterval(timer);
  }, [selectedId, detail, analysis, loadDetail, loadList]);

  const handleUpload = async (e) => {
    e.preventDefault();
    if (!uploadForm.file) {
      setAlert({ tone: 'warning', text: 'Select a PDF or DOCX resume file first.' });
      return;
    }
    setUploading(true);
    setAlert(null);
    try {
      const fd = new FormData();
      fd.append('file', uploadForm.file);
      if (uploadForm.title.trim()) fd.append('title', uploadForm.title.trim());
      if (uploadForm.is_preferred) fd.append('is_preferred', 'true');
      const created = await apiFetch('/api/resumes/', { method: 'POST', body: fd });
      setUploadForm({ title: '', is_preferred: false, file: null });
      if (fileInputRef.current) fileInputRef.current.value = '';
      setAlert({ tone: 'success', text: 'Resume uploaded and queued for extraction.' });
      await loadList(created.id);
      setSelectedId(created.id);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Resume upload failed.') });
    } finally {
      setUploading(false);
    }
  };

  const handleSetPreferred = async (resumeId) => {
    setAlert(null);
    try {
      await apiFetch(`/api/resumes/${resumeId}/set-preferred/`, { method: 'POST' });
      setAlert({ tone: 'success', text: 'Default resume updated.' });
      await loadList(resumeId);
      if (resumeId === selectedId) loadDetail(resumeId, true);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not update default resume.') });
    }
  };

  const handleRetry = async (resumeId) => {
    setAlert(null);
    try {
      await apiFetch(`/api/resumes/${resumeId}/retry/`, { method: 'POST' });
      setAlert({ tone: 'info', text: 'Reprocessing started.' });
      await loadList(resumeId);
      await loadDetail(resumeId);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not reprocess resume.') });
    }
  };

  const handleRenameSubmit = async (e) => {
    e.preventDefault();
    if (!detail) return;
    try {
      await apiFetch(`/api/resumes/${detail.id}/`, {
        method: 'PATCH',
        body: JSON.stringify({ title: renameTitle.trim() }),
      });
      setRenameOpen(false);
      setAlert({ tone: 'success', text: 'Resume title updated.' });
      await loadList(detail.id);
      await loadDetail(detail.id, true);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not rename resume.') });
    }
  };

  const handleDelete = async () => {
    if (!confirmDelete) return;
    try {
      await apiFetch(`/api/resumes/${confirmDelete.id}/`, { method: 'DELETE' });
      const deletedId = confirmDelete.id;
      setConfirmDelete(null);
      setAlert({ tone: 'success', text: 'Resume deleted.' });
      await loadList(selectedId === deletedId ? null : selectedId);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not delete resume.') });
    }
  };

  const handleSaveReview = async () => {
    if (!detail) return;
    setSavingReview(true);
    setAlert(null);
    try {
      const reviewed = {
        personal: { ...reviewPersonal },
        summary: reviewSummary,
      };
      for (const key of Object.keys(SECTION_LABELS)) {
        try {
          reviewed[key] = normalizeSectionList(key, reviewSections[key] || '');
        } catch {
          setAlert({ tone: 'error', text: `Invalid JSON format in "${SECTION_LABELS[key]}".` });
          setSavingReview(false);
          return;
        }
      }
      await apiFetch(`/api/resumes/${detail.id}/extraction/`, {
        method: 'PATCH',
        body: JSON.stringify({ reviewed_data: reviewed }),
      });
      setAlert({ tone: 'success', text: 'Reviewed extraction saved.' });
      await loadDetail(detail.id);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not save reviewed extraction.') });
    } finally {
      setSavingReview(false);
    }
  };

  const handleConfirmProfile = async () => {
    if (!detail) return;
    if (selectedPersonal.length === 0 && selectedSections.length === 0) {
      setAlert({ tone: 'warning', text: 'Select at least one personal field or section to confirm.' });
      return;
    }
    setConfirmingProfile(true);
    setAlert(null);
    try {
      await apiFetch(`/api/resumes/${detail.id}/confirm-profile/`, {
        method: 'POST',
        body: JSON.stringify({
          personal_fields: selectedPersonal,
          sections: selectedSections,
          overwrite_existing: overwriteExisting,
        }),
      });
      setAlert({
        tone: 'success',
        text: 'Selected reviewed fields confirmed into your verified Candidate Profile.',
      });
      setSelectedPersonal([]);
      setSelectedSections([]);
      await loadDetail(detail.id);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Profile confirmation failed.') });
    } finally {
      setConfirmingProfile(false);
    }
  };

  const handleRunAnalysis = async (refresh = false) => {
    if (!detail) return;
    setAnalyzing(true);
    setAlert(null);
    try {
      const data = await apiFetch(`/api/resumes/${detail.id}/analysis/`, {
        method: 'POST',
        body: JSON.stringify({ refresh }),
      });
      setAnalysis(data);
      setActiveTab('intelligence');
      setAlert({
        tone: 'info',
        text: data.status === 'completed' ? 'AI resume analysis loaded.' : 'AI resume analysis queued.',
      });
      await loadList(detail.id);
    } catch (err) {
      setAlert({ tone: 'error', text: formatError(err?.data || err?.message, 'Could not start AI resume analysis.') });
    } finally {
      setAnalyzing(false);
    }
  };

  const toggleItem = (list, setList, value) => {
    setList((prev) => (prev.includes(value) ? prev.filter((x) => x !== value) : [...prev, value]));
  };

  const extraction = detail?.extraction;
  const conflicts = extraction?.conflicts_with_profile || [];
  const analysisData = analysis?.analysis_data || {};
  const comparison = analysis?.profile_comparison;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Resume Library"
        description="Upload private PDF or DOCX resumes, review parsed extractions before updating your verified profile, and run AI resume intelligence."
      />

      {alert && (
        <Alert tone={alert.tone} onDismiss={() => setAlert(null)}>
          {alert.text}
        </Alert>
      )}

      {/* Upload bar */}
      <Card>
        <form onSubmit={handleUpload} className="grid gap-4 md:grid-cols-12 md:items-end">
          <div className="md:col-span-4">
            <span className="mb-1.5 block text-[13px] font-semibold text-on-surface">
              Resume File (PDF or DOCX)
            </span>
            <label
              htmlFor="resume-file-input"
              className="hf-focus-ring flex w-full cursor-pointer items-center justify-between gap-2 rounded border border-outline-variant bg-surface-lowest px-2.5 py-[5px] transition-colors hover:border-outline/70"
            >
              <div className="flex min-w-0 items-center gap-2">
                <span className="inline-flex shrink-0 items-center gap-1 rounded-sm bg-surface-low px-2 py-1 text-[12px] font-semibold text-primary">
                  <Icon name="upload_file" size={14} />
                  Browse
                </span>
                <span
                  className={`truncate text-[13px] ${
                    uploadForm.file ? 'font-medium text-on-surface' : 'text-outline'
                  }`}
                >
                  {uploadForm.file ? uploadForm.file.name : 'Choose PDF or DOCX...'}
                </span>
              </div>
              {uploadForm.file ? (
                <button
                  type="button"
                  aria-label="Clear selected file"
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setUploadForm((f) => ({ ...f, file: null }));
                    if (fileInputRef.current) fileInputRef.current.value = '';
                  }}
                  className="shrink-0 rounded-sm p-0.5 text-on-surface-variant hover:bg-surface-low hover:text-on-surface"
                >
                  <Icon name="close" size={15} />
                </button>
              ) : (
                <span className="shrink-0 font-mono text-[10px] uppercase tracking-wider text-outline">
                  Max 5 MB
                </span>
              )}
              <input
                id="resume-file-input"
                type="file"
                ref={fileInputRef}
                className="sr-only"
                accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                onChange={(e) => setUploadForm((f) => ({ ...f, file: e.target.files?.[0] || null }))}
              />
            </label>
          </div>
          <div className="md:col-span-4">
            <Input
              label="Display Title (optional)"
              placeholder="e.g. Backend Engineer — 2026"
              value={uploadForm.title}
              onChange={(e) => setUploadForm((f) => ({ ...f, title: e.target.value }))}
            />
          </div>
          <div className="flex items-center gap-2 pb-2 md:col-span-2">
            <input
              id="upload-preferred"
              type="checkbox"
              checked={uploadForm.is_preferred}
              onChange={(e) => setUploadForm((f) => ({ ...f, is_preferred: e.target.checked }))}
              className="h-4 w-4 rounded border-outline-variant text-primary accent-primary"
            />
            <label htmlFor="upload-preferred" className="text-xs font-medium text-on-surface">
              Set default
            </label>
          </div>
          <div className="md:col-span-2">
            <Button type="submit" loading={uploading} className="w-full" icon="upload_file">
              Upload
            </Button>
          </div>
        </form>
      </Card>

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left library list */}
        <div className="space-y-3 lg:col-span-4">
          <div className="flex items-center justify-between px-1">
            <h2 className="text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
              Stored Resumes ({resumes.length})
            </h2>
          </div>

          {loading ? (
            <div className="space-y-3">
              <Skeleton className="h-24" />
              <Skeleton className="h-24" />
            </div>
          ) : resumes.length === 0 ? (
            <EmptyState
              icon="description"
              title="No resumes uploaded"
              description="Upload a PDF or DOCX resume to start extraction and profile verification."
            />
          ) : (
            <div className="space-y-2.5">
              {resumes.map((r) => {
                const active = r.id === selectedId;
                return (
                  <button
                    key={r.id}
                    type="button"
                    onClick={() => setSelectedId(r.id)}
                    className={`w-full rounded-[8px] border p-4 text-left transition ${
                      active
                        ? 'border-primary bg-surface-low ring-1 ring-primary/20'
                        : 'border-outline-variant bg-white hover:border-outline-variant'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="truncate font-display text-sm font-semibold text-on-surface">{r.title}</p>
                        <p className="mt-0.5 truncate font-mono text-[11px] text-on-surface-variant">
                          {r.original_filename}
                        </p>
                      </div>
                      {r.is_preferred && <Badge tone="primary">Default</Badge>}
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2">
                      <Badge tone={statusTone(r.processing_status)}>{titleCase(r.processing_status)}</Badge>
                      {r.intelligence_status && (
                        <Badge tone={statusTone(r.intelligence_status)}>
                          AI: {titleCase(r.intelligence_status)}
                        </Badge>
                      )}
                      <span className="ml-auto font-mono text-[11px] text-outline tabular-nums">
                        {formatFileSize(r.file_size)}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Right detail workspace */}
        <div className="space-y-4 lg:col-span-8">
          {!selectedId ? (
            <Card>
              <EmptyState
                icon="find_in_page"
                title="Select a resume"
                description="Choose a resume from the library to review extracted data, confirm profile fields, or run AI intelligence."
              />
            </Card>
          ) : detailLoading || !detail ? (
            <Card>
              <Skeleton className="h-64" />
            </Card>
          ) : (
            <Card className="space-y-5">
              {/* Header actions */}
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-surface-variant pb-4">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-display text-lg font-semibold text-on-surface">{detail.title}</h2>
                    {detail.is_preferred && <Badge tone="primary">Default</Badge>}
                    <Badge tone={statusTone(detail.processing_status)}>
                      {titleCase(detail.processing_status)}
                    </Badge>
                  </div>
                  <p className="mt-1 font-mono text-xs text-on-surface-variant">
                    {detail.original_filename} · {detail.file_format?.toUpperCase()} ·{' '}
                    {formatFileSize(detail.file_size)} · Uploaded {formatDate(detail.uploaded_at)}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="sm"
                    variant="secondary"
                    icon="edit"
                    onClick={() => {
                      setRenameTitle(detail.title);
                      setRenameOpen(true);
                    }}
                  >
                    Rename
                  </Button>
                  <a
                    href={`/api/resumes/${detail.id}/download/`}
                    className="inline-flex items-center gap-1.5 rounded-[6px] border border-outline-variant bg-white px-3 py-1.5 text-xs font-medium text-on-surface transition hover:border-outline-variant hover:bg-surface-low"
                  >
                    <Icon name="download" className="text-[16px]" />
                    Download
                  </a>
                  {!detail.is_preferred && (
                    <Button
                      size="sm"
                      variant="secondary"
                      icon="star"
                      onClick={() => handleSetPreferred(detail.id)}
                    >
                      Make Default
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="secondary"
                    icon="refresh"
                    onClick={() => handleRetry(detail.id)}
                  >
                    Reprocess
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    icon="delete"
                    onClick={() => setConfirmDelete(detail)}
                  >
                    Delete
                  </Button>
                </div>
              </div>

              {detail.processing_error && (
                <Alert tone="error">Processing error: {detail.processing_error}</Alert>
              )}

              {/* Tabs */}
              <div className="flex flex-wrap gap-2 border-b border-outline-variant">
                {[
                  { id: 'extraction', label: 'Extraction & Confirm' },
                  { id: 'intelligence', label: 'AI Resume Intelligence' },
                  { id: 'comparison', label: 'Profile Comparison' },
                ].map((tab) => (
                  <button
                    key={tab.id}
                    type="button"
                    onClick={() => setActiveTab(tab.id)}
                    className={`border-b-2 px-3 py-2 text-sm font-medium transition ${
                      activeTab === tab.id
                        ? 'border-primary text-primary'
                        : 'border-transparent text-on-surface-variant hover:text-on-surface'
                    }`}
                  >
                    {tab.label}
                  </button>
                ))}
              </div>

              {activeTab === 'extraction' && (
                <div className="space-y-5">
                  {!extraction ? (
                    <Alert tone="info">
                      Extraction is not available yet. Status: {titleCase(detail.processing_status)}.
                    </Alert>
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-on-surface-variant">
                        <span>
                          Parser: <span className="font-mono">{extraction.parser_version || 'unknown'}</span>
                          {extraction.confirmed_at && ` · Last confirmed ${formatDate(extraction.confirmed_at)}`}
                        </span>
                        <Badge tone={extraction.is_user_reviewed ? 'verified' : 'warning'}>
                          {extraction.is_user_reviewed ? 'User Reviewed' : 'Unreviewed Extraction'}
                        </Badge>
                      </div>

                      {conflicts.length > 0 && (
                        <Alert tone="warning">
                          <strong>{conflicts.length} conflict(s)</strong> differ from your verified Candidate Profile.
                          Existing verified values remain untouched unless you explicitly check overwrite below.
                        </Alert>
                      )}

                      {extraction.missing_sections?.length > 0 && (
                        <div className="rounded-[6px] border border-outline-variant bg-surface-low px-3 py-2 text-xs text-on-surface-variant">
                          <strong>Missing sections:</strong>{' '}
                          {extraction.missing_sections.map((s) => titleCase(s)).join(', ')}
                        </div>
                      )}

                      {/* Personal fields */}
                      <div className="space-y-3">
                        <h3 className="font-display text-sm font-semibold text-on-surface">
                          Personal &amp; Contact Fields
                        </h3>
                        <div className="grid gap-3 sm:grid-cols-2">
                          {Object.keys(PERSONAL_LABELS)
                            .filter((k) => k !== 'summary')
                            .map((key) => (
                              <div key={key} className="space-y-1">
                                <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                                  <input
                                    type="checkbox"
                                    checked={selectedPersonal.includes(key)}
                                    onChange={() => toggleItem(selectedPersonal, setSelectedPersonal, key)}
                                    className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                                  />
                                  {PERSONAL_LABELS[key]}
                                </label>
                                <Input
                                  value={reviewPersonal[key] || ''}
                                  onChange={(e) =>
                                    setReviewPersonal((p) => ({ ...p, [key]: e.target.value }))
                                  }
                                />
                              </div>
                            ))}
                        </div>
                        <div className="space-y-1">
                          <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                            <input
                              type="checkbox"
                              checked={selectedPersonal.includes('summary')}
                              onChange={() => toggleItem(selectedPersonal, setSelectedPersonal, 'summary')}
                              className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                            />
                            Professional Summary
                          </label>
                          <Textarea
                            rows={3}
                            value={reviewSummary}
                            onChange={(e) => setReviewSummary(e.target.value)}
                          />
                        </div>
                      </div>

                      {/* Multi-entry sections */}
                      <div className="space-y-3">
                        <h3 className="font-display text-sm font-semibold text-on-surface">
                          Extracted Sections (check sections to confirm into Candidate Profile)
                        </h3>
                        <p className="text-xs text-on-surface-variant">
                          Skills and languages use comma-separated values. Structured sections use JSON arrays.
                        </p>
                        <div className="grid gap-3 md:grid-cols-2">
                          {Object.keys(SECTION_LABELS).map((sec) => (
                            <div key={sec} className="space-y-1">
                              <label className="flex items-center gap-2 text-xs font-medium text-on-surface">
                                <input
                                  type="checkbox"
                                  checked={selectedSections.includes(sec)}
                                  onChange={() => toggleItem(selectedSections, setSelectedSections, sec)}
                                  className="h-3.5 w-3.5 rounded border-outline-variant text-primary"
                                />
                                {SECTION_LABELS[sec]}
                              </label>
                              <Textarea
                                rows={SIMPLE_LIST_SECTIONS.has(sec) ? 2 : 4}
                                className={!SIMPLE_LIST_SECTIONS.has(sec) ? 'font-mono text-xs' : ''}
                                value={reviewSections[sec] || ''}
                                onChange={(e) =>
                                  setReviewSections((prev) => ({ ...prev, [sec]: e.target.value }))
                                }
                              />
                            </div>
                          ))}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-surface-variant pt-4">
                        <label className="flex items-center gap-2 text-xs text-on-surface">
                          <input
                            type="checkbox"
                            checked={overwriteExisting}
                            onChange={(e) => setOverwriteExisting(e.target.checked)}
                            className="h-4 w-4 rounded border-outline-variant text-primary"
                          />
                          Overwrite existing verified values for checked items only
                        </label>
                        <div className="flex flex-wrap gap-2">
                          <Button
                            variant="secondary"
                            loading={savingReview}
                            icon="save"
                            onClick={handleSaveReview}
                          >
                            Save Review Draft
                          </Button>
                          <Button
                            loading={confirmingProfile}
                            icon="verified"
                            onClick={handleConfirmProfile}
                          >
                            Confirm Selected into Profile
                          </Button>
                        </div>
                      </div>
                    </>
                  )}
                </div>
              )}

              {activeTab === 'intelligence' && (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="text-xs text-on-surface-variant">
                      AI observations are supporting signals only and never overwrite verified profile facts.
                    </div>
                    <div className="flex gap-2">
                      <Button
                        size="sm"
                        loading={analyzing}
                        icon="auto_awesome"
                        onClick={() => handleRunAnalysis(false)}
                      >
                        {analysis ? 'Check / Run AI Analysis' : 'Run AI Analysis'}
                      </Button>
                      {analysis && (
                        <Button
                          size="sm"
                          variant="secondary"
                          loading={analyzing}
                          icon="refresh"
                          onClick={() => handleRunAnalysis(true)}
                        >
                          Refresh
                        </Button>
                      )}
                    </div>
                  </div>

                  {!analysis ? (
                    <EmptyState
                      icon="psychology"
                      title="No AI analysis yet"
                      description="Run AI Resume Intelligence to inspect strengths, gaps, evidence-backed skills, and completeness observations."
                    />
                  ) : (
                    <>
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={statusTone(analysis.status)}>{titleCase(analysis.status)}</Badge>
                        {analysis.ai_provider && (
                          <Badge tone="neutral">
                            {analysis.ai_provider} · {analysis.ai_model || 'default'}
                          </Badge>
                        )}
                        {analysis.prompt_version && (
                          <Badge tone="neutral">Prompt {analysis.prompt_version}</Badge>
                        )}
                        {analysis.cache_hit && <Badge tone="verified">Cache Hit</Badge>}
                        {analysis.fallback_used && <Badge tone="warning">Fallback Used</Badge>}
                      </div>

                      {analysis.error_message && (
                        <Alert tone={analysis.is_stale ? 'warning' : 'error'}>
                          {analysis.error_message}
                        </Alert>
                      )}

                      {analysis.status === 'completed' && (
                        <div className="space-y-4">
                          {analysisData.professional_summary && (
                            <div className="rounded-[6px] border border-outline-variant bg-surface-low p-3 text-sm text-on-surface">
                              {analysisData.professional_summary}
                            </div>
                          )}
                          <div className="grid gap-4 md:grid-cols-2">
                            <div>
                              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                                Identified Skills
                              </h4>
                              {renderListItems(analysisData.identified_skills || analysisData.technical_skills)}
                            </div>
                            <div>
                              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                                Technical Strengths
                              </h4>
                              {renderListItems(analysisData.technical_strengths || analysisData.strengths)}
                            </div>
                            <div>
                              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                                Potential Skill Gaps
                              </h4>
                              {renderListItems(analysisData.potential_skill_gaps || analysisData.skill_gaps)}
                            </div>
                            <div>
                              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                                Missing or Unclear Info
                              </h4>
                              {renderListItems(analysisData.missing_or_unclear_information || analysisData.missing_information)}
                            </div>
                            <div className="md:col-span-2">
                              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                                Improvement Suggestions
                              </h4>
                              {renderListItems(
                                analysisData.areas_to_improve || analysisData.improvement_suggestions
                              )}
                            </div>
                          </div>
                        </div>
                      )}
                    </>
                  )}
                </div>
              )}

              {activeTab === 'comparison' && (
                <div className="space-y-4">
                  {!comparison ? (
                    <EmptyState
                      icon="compare_arrows"
                      title="No profile comparison available"
                      description="Complete AI Resume Intelligence to compare resume observations against your verified Candidate Profile."
                    />
                  ) : (
                    <div className="grid gap-4 md:grid-cols-2">
                      {Object.entries(comparison).map(([k, v]) => (
                        <div key={k} className="rounded-[6px] border border-outline-variant p-3">
                          <h4 className="mb-2 text-xs font-semibold uppercase tracking-wider text-on-surface-variant">
                            {titleCase(k)}
                          </h4>
                          {Array.isArray(v) ? (
                            renderListItems(v)
                          ) : (
                            <p className="text-xs text-on-surface">
                              {typeof v === 'object' ? JSON.stringify(v) : String(v ?? '—')}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </Card>
          )}
        </div>
      </div>

      {/* Rename Modal */}
      <Modal
        open={renameOpen}
        onClose={() => setRenameOpen(false)}
        title="Rename Resume"
        footer={
          <>
            <Button variant="secondary" onClick={() => setRenameOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" form="rename-resume-form">
              Save Title
            </Button>
          </>
        }
      >
        <form id="rename-resume-form" onSubmit={handleRenameSubmit}>
          <Input
            label="Display Title"
            value={renameTitle}
            onChange={(e) => setRenameTitle(e.target.value)}
            required
          />
        </form>
      </Modal>

      {/* Delete Modal */}
      <Modal
        open={Boolean(confirmDelete)}
        onClose={() => setConfirmDelete(null)}
        title="Delete Resume"
        footer={
          <>
            <Button variant="secondary" onClick={() => setConfirmDelete(null)}>
              Cancel
            </Button>
            <Button variant="danger" onClick={handleDelete}>
              Delete Permanently
            </Button>
          </>
        }
      >
        <p className="text-sm text-on-surface-variant">
          Delete <strong>{confirmDelete?.title}</strong> and its stored file from the Resume Library? Your
          verified Candidate Profile data will not be removed.
        </p>
      </Modal>
    </div>
  );
}
