import React, { useEffect, useState } from 'react';
import { Alert, Badge, Button, Card, EmptyState, Input, Modal, PageHeader, Select, Skeleton, Textarea } from '../components/UI';
import { apiFetch, formatError, titleCase } from '../lib/api';

const EMPTY_PERSONAL = {
  full_name: '',
  headline: '',
  summary: '',
  phone: '',
  contact_email: '',
  city: '',
  state: '',
  country: '',
  linkedin_url: '',
  github_url: '',
  portfolio_url: '',
  other_url: '',
};

const SECTIONS = [
  {
    key: 'educations',
    endpoint: 'educations',
    label: 'Education',
    titleFn: (i) => `${i.degree}${i.field_of_study ? ` — ${i.field_of_study}` : ''}`,
    subFn: (i) => `${i.institution}${i.start_date ? ` · ${i.start_date} – ${i.is_current ? 'Present' : i.end_date || 'N/A'}` : ''}${i.grade ? ` · ${i.grade}` : ''}`,
    fields: [
      { name: 'institution', label: 'Institution', required: true },
      { name: 'degree', label: 'Degree', required: true },
      { name: 'field_of_study', label: 'Field of Study' },
      { name: 'grade', label: 'Grade / GPA' },
      { name: 'start_date', label: 'Start Date', type: 'date' },
      { name: 'end_date', label: 'End Date', type: 'date' },
      { name: 'is_current', label: 'Currently studying', type: 'checkbox' },
      { name: 'description', label: 'Description', type: 'textarea' },
    ],
  },
  {
    key: 'skills',
    endpoint: 'skills',
    label: 'Skills',
    titleFn: (i) => i.name,
    subFn: (i) => `${titleCase(i.category)}${i.proficiency ? ` · ${titleCase(i.proficiency)}` : ''}${i.years_of_experience != null ? ` · ${i.years_of_experience} yrs` : ''}`,
    fields: [
      { name: 'name', label: 'Skill Name', required: true },
      { name: 'category', label: 'Category', type: 'select', defaultValue: 'technical', options: [{ value: 'technical', label: 'Technical' }, { value: 'non_technical', label: 'Non-Technical' }] },
      { name: 'proficiency', label: 'Proficiency', type: 'select', options: [{ value: '', label: 'Not specified' }, { value: 'beginner', label: 'Beginner' }, { value: 'intermediate', label: 'Intermediate' }, { value: 'advanced', label: 'Advanced' }, { value: 'expert', label: 'Expert' }] },
      { name: 'years_of_experience', label: 'Years of Experience', type: 'number', min: 0, max: 60 },
    ],
  },
  {
    key: 'experiences',
    endpoint: 'experiences',
    label: 'Work Experience',
    titleFn: (i) => `${i.role_title} — ${i.company_name}`,
    subFn: (i) => `${i.location || 'Unspecified location'} · ${titleCase(i.work_mode || 'unspecified')} · ${i.start_date || ''} – ${i.is_current ? 'Present' : i.end_date || 'N/A'}`,
    fields: [
      { name: 'company_name', label: 'Company', required: true },
      { name: 'role_title', label: 'Role Title', required: true },
      { name: 'location', label: 'Location' },
      { name: 'work_mode', label: 'Work Mode', type: 'select', options: [{ value: '', label: 'Unspecified' }, { value: 'remote', label: 'Remote' }, { value: 'hybrid', label: 'Hybrid' }, { value: 'onsite', label: 'On-site' }] },
      { name: 'start_date', label: 'Start Date', type: 'date' },
      { name: 'end_date', label: 'End Date', type: 'date' },
      { name: 'is_current', label: 'Current role', type: 'checkbox' },
      { name: 'description', label: 'Description', type: 'textarea' },
    ],
  },
  {
    key: 'internships',
    endpoint: 'internships',
    label: 'Internships',
    titleFn: (i) => `${i.role_title} — ${i.company_name}`,
    subFn: (i) => `${i.location || 'Unspecified location'} · ${i.start_date || ''} – ${i.is_current ? 'Present' : i.end_date || 'N/A'}`,
    fields: [
      { name: 'company_name', label: 'Organization', required: true },
      { name: 'role_title', label: 'Role Title', required: true },
      { name: 'location', label: 'Location' },
      { name: 'work_mode', label: 'Work Mode', type: 'select', options: [{ value: '', label: 'Unspecified' }, { value: 'remote', label: 'Remote' }, { value: 'hybrid', label: 'Hybrid' }, { value: 'onsite', label: 'On-site' }] },
      { name: 'start_date', label: 'Start Date', type: 'date' },
      { name: 'end_date', label: 'End Date', type: 'date' },
      { name: 'is_current', label: 'Current internship', type: 'checkbox' },
      { name: 'description', label: 'Description', type: 'textarea' },
    ],
  },
  {
    key: 'projects',
    endpoint: 'projects',
    label: 'Projects',
    titleFn: (i) => i.title,
    subFn: (i) => `${i.role || 'Contributor'}${Array.isArray(i.tech_stack) && i.tech_stack.length ? ` · ${i.tech_stack.join(', ')}` : ''}`,
    fields: [
      { name: 'title', label: 'Project Title', required: true },
      { name: 'role', label: 'Your Role' },
      { name: 'tech_stack', label: 'Tech Stack (comma-separated)', type: 'list' },
      { name: 'project_url', label: 'Live URL', type: 'url' },
      { name: 'repo_url', label: 'Repository URL', type: 'url' },
      { name: 'start_date', label: 'Start Date', type: 'date' },
      { name: 'end_date', label: 'End Date', type: 'date' },
      { name: 'is_ongoing', label: 'Ongoing project', type: 'checkbox' },
      { name: 'description', label: 'Description', type: 'textarea' },
    ],
  },
  {
    key: 'certifications',
    endpoint: 'certifications',
    label: 'Certifications',
    titleFn: (i) => i.name,
    subFn: (i) => `${i.issuing_organization || 'Issuer unspecified'}${i.issue_date ? ` · Issued ${i.issue_date}` : ''}`,
    fields: [
      { name: 'name', label: 'Certification Name', required: true },
      { name: 'issuing_organization', label: 'Issuing Organization' },
      { name: 'issue_date', label: 'Issue Date', type: 'date' },
      { name: 'expiration_date', label: 'Expiration Date', type: 'date' },
      { name: 'does_not_expire', label: 'Does not expire', type: 'checkbox' },
      { name: 'credential_id', label: 'Credential ID' },
      { name: 'credential_url', label: 'Credential URL', type: 'url' },
    ],
  },
  {
    key: 'languages',
    endpoint: 'languages',
    label: 'Languages',
    titleFn: (i) => i.name,
    subFn: (i) => titleCase(i.proficiency || 'Not specified'),
    fields: [
      { name: 'name', label: 'Language', required: true },
      { name: 'proficiency', label: 'Proficiency', type: 'select', options: [{ value: 'basic', label: 'Basic' }, { value: 'conversational', label: 'Conversational' }, { value: 'fluent', label: 'Fluent' }, { value: 'native', label: 'Native' }], defaultValue: 'fluent' },
    ],
  },
];

function buildInitialItem(section, existing) {
  const data = {};
  for (const f of section.fields) {
    if (existing) {
      data[f.name] = f.type === 'list' ? (Array.isArray(existing[f.name]) ? existing[f.name].join(', ') : '') : (existing[f.name] ?? (f.type === 'checkbox' ? false : ''));
    } else {
      data[f.name] = f.type === 'checkbox' ? false : (f.defaultValue ?? '');
    }
  }
  return data;
}

export default function ProfilePage() {
  const [profile, setProfile] = useState(null);
  const [personal, setPersonal] = useState(EMPTY_PERSONAL);
  const [tab, setTab] = useState('personal');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState(null);
  const [modalState, setModalState] = useState(null); // { section, existing, form }

  async function loadProfile() {
    const res = await apiFetch('/api/profile/');
    if (res.ok && res.data) {
      setProfile(res.data);
      const nextPersonal = { ...EMPTY_PERSONAL };
      for (const k of Object.keys(EMPTY_PERSONAL)) nextPersonal[k] = res.data[k] || '';
      setPersonal(nextPersonal);
    } else {
      setProfile(null);
    }
    setLoading(false);
  }

  useEffect(() => {
    loadProfile();
  }, []);

  async function savePersonal(e) {
    e.preventDefault();
    setSaving(true);
    setMsg(null);
    try {
      const method = profile ? 'PATCH' : 'POST';
      const res = await apiFetch('/api/profile/', { method, body: personal });
      if (!res.ok) {
        setMsg({ tone: 'error', text: formatError(res.data, 'Failed to save personal details.') });
        return;
      }
      setProfile(res.data);
      setMsg({ tone: 'success', text: profile ? 'Personal profile updated.' : 'Candidate profile created.' });
    } finally {
      setSaving(false);
    }
  }

  async function saveSectionItem(e) {
    e.preventDefault();
    if (!modalState) return;
    setSaving(true);
    setMsg(null);
    const { section, existing, form } = modalState;
    const payload = {};
    for (const f of section.fields) {
      const val = form[f.name];
      if (f.type === 'list') {
        payload[f.name] = String(val || '').split(',').map((s) => s.trim()).filter(Boolean);
      } else if (f.type === 'date') {
        payload[f.name] = val || null;
      } else if (f.type === 'number') {
        payload[f.name] = val === '' || val == null ? null : Number(val);
      } else {
        payload[f.name] = val;
      }
    }
    try {
      const url = existing ? `/api/profile/${section.endpoint}/${existing.id}/` : `/api/profile/${section.endpoint}/`;
      const res = await apiFetch(url, { method: existing ? 'PATCH' : 'POST', body: payload });
      if (!res.ok) {
        setMsg({ tone: 'error', text: formatError(res.data, `Failed to save ${section.label.toLowerCase()}.`) });
        return;
      }
      setModalState(null);
      await loadProfile();
      setMsg({ tone: 'success', text: `${section.label} entry saved.` });
    } finally {
      setSaving(false);
    }
  }

  async function deleteSectionItem(section, id) {
    setMsg(null);
    const res = await apiFetch(`/api/profile/${section.endpoint}/${id}/`, { method: 'DELETE' });
    if (!res.ok) {
      setMsg({ tone: 'error', text: formatError(res.data, 'Failed to delete entry.') });
      return;
    }
    await loadProfile();
    setMsg({ tone: 'success', text: 'Entry removed.' });
  }

  if (loading) return <Skeleton rows={5} />;

  const activeSection = SECTIONS.find((s) => s.key === tab);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Source of Truth"
        title="Candidate Profile"
        description="Verified facts used for job evaluation, resume recommendations, and application mapping. Nothing here is altered automatically by AI."
      />

      {msg ? <Alert tone={msg.tone} onDismiss={() => setMsg(null)}>{msg.text}</Alert> : null}

      <div className="flex flex-wrap gap-1.5 border-b border-outline-variant pb-3" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === 'personal'}
          onClick={() => setTab('personal')}
          className={`px-3 py-1.5 rounded text-[13px] font-medium border ${
            tab === 'personal'
              ? 'bg-secondary-container text-primary border-primary/25 font-semibold'
              : 'bg-surface-lowest text-on-surface-variant border-outline-variant hover:bg-surface-low'
          }`}
        >
          Personal &amp; Contact
        </button>
        {SECTIONS.map((s) => (
          <button
            key={s.key}
            type="button"
            role="tab"
            aria-selected={tab === s.key}
            disabled={!profile}
            onClick={() => setTab(s.key)}
            className={`px-3 py-1.5 rounded text-[13px] font-medium border disabled:opacity-45 ${
              tab === s.key
                ? 'bg-secondary-container text-primary border-primary/25 font-semibold'
                : 'bg-surface-lowest text-on-surface-variant border-outline-variant hover:bg-surface-low'
            }`}
          >
            {s.label} ({(profile?.[s.key] || []).length})
          </button>
        ))}
      </div>

      {tab === 'personal' ? (
        <Card>
          <form onSubmit={savePersonal} className="space-y-5">
            {!profile ? (
              <Alert tone="info">Save your personal information first to unlock Education, Skills, Experience, Internships, Projects, Certifications, and Languages.</Alert>
            ) : null}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <Input label="Full Name *" name="full_name" required value={personal.full_name} onChange={(e) => setPersonal({ ...personal, full_name: e.target.value })} />
              <Input label="Headline" name="headline" value={personal.headline} onChange={(e) => setPersonal({ ...personal, headline: e.target.value })} placeholder="e.g. Backend Engineer — Python & Django" />
              <Input label="Contact Email" name="contact_email" type="email" value={personal.contact_email} onChange={(e) => setPersonal({ ...personal, contact_email: e.target.value })} />
              <Input label="Phone" name="phone" value={personal.phone} onChange={(e) => setPersonal({ ...personal, phone: e.target.value })} placeholder="+91 ..." />
              <Input label="City" name="city" value={personal.city} onChange={(e) => setPersonal({ ...personal, city: e.target.value })} />
              <Input label="State" name="state" value={personal.state} onChange={(e) => setPersonal({ ...personal, state: e.target.value })} />
              <Input label="Country" name="country" value={personal.country} onChange={(e) => setPersonal({ ...personal, country: e.target.value })} />
              <Input label="LinkedIn URL" name="linkedin_url" type="url" value={personal.linkedin_url} onChange={(e) => setPersonal({ ...personal, linkedin_url: e.target.value })} />
              <Input label="GitHub URL" name="github_url" type="url" value={personal.github_url} onChange={(e) => setPersonal({ ...personal, github_url: e.target.value })} />
              <Input label="Portfolio URL" name="portfolio_url" type="url" value={personal.portfolio_url} onChange={(e) => setPersonal({ ...personal, portfolio_url: e.target.value })} />
              <Input label="Other URL" name="other_url" type="url" value={personal.other_url} onChange={(e) => setPersonal({ ...personal, other_url: e.target.value })} />
            </div>
            <Textarea label="Professional Summary" name="summary" rows={4} value={personal.summary} onChange={(e) => setPersonal({ ...personal, summary: e.target.value })} />
            <div className="flex justify-end">
              <Button type="submit" loading={saving} icon="save">{profile ? 'Save Profile Changes' : 'Create Candidate Profile'}</Button>
            </div>
          </form>
        </Card>
      ) : activeSection ? (
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-2">
            <h2 className="font-display text-[19px] font-semibold text-on-surface m-0">{activeSection.label}</h2>
            <Button
              size="sm"
              icon="add"
              onClick={() => setModalState({ section: activeSection, existing: null, form: buildInitialItem(activeSection, null) })}
            >
              Add {activeSection.label}
            </Button>
          </div>
          {(profile?.[activeSection.key] || []).length === 0 ? (
            <EmptyState
              icon="playlist_add"
              title={`No ${activeSection.label.toLowerCase()} added yet`}
              description="Add verified information manually or confirm extracted entries from your Resume Library."
            />
          ) : (
            <div className="space-y-2.5">
              {(profile[activeSection.key] || []).map((item) => (
                <Card key={item.id} padding="p-4" className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-[14px] font-semibold text-on-surface m-0">{activeSection.titleFn(item)}</h3>
                      <Badge tone={item.source === 'resume_extracted' ? 'primary' : 'verified'} mono>
                        {item.source === 'resume_extracted' ? 'Resume' : 'User'}
                      </Badge>
                    </div>
                    <p className="text-[12px] text-on-surface-variant mt-1 mb-0">{activeSection.subFn(item)}</p>
                    {item.description ? <p className="text-[13px] text-on-surface-variant mt-2 mb-0 whitespace-pre-line">{item.description}</p> : null}
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => setModalState({ section: activeSection, existing: item, form: buildInitialItem(activeSection, item) })}
                    >
                      Edit
                    </Button>
                    <Button size="sm" variant="danger-soft" onClick={() => deleteSectionItem(activeSection, item.id)}>
                      Delete
                    </Button>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      ) : null}

      <Modal
        open={Boolean(modalState)}
        title={modalState ? `${modalState.existing ? 'Edit' : 'Add'} ${modalState.section.label}` : ''}
        onClose={() => setModalState(null)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setModalState(null)}>Cancel</Button>
            <Button type="submit" form="profile-item-form" loading={saving}>Save Entry</Button>
          </>
        }
      >
        {modalState ? (
          <form id="profile-item-form" onSubmit={saveSectionItem} className="space-y-4">
            {modalState.section.fields.map((f) => {
              const val = modalState.form[f.name];
              const setVal = (v) => setModalState((prev) => ({ ...prev, form: { ...prev.form, [f.name]: v } }));
              if (f.type === 'checkbox') {
                return (
                  <label key={f.name} className="flex items-center gap-2 text-[13px] font-medium text-on-surface">
                    <input type="checkbox" checked={Boolean(val)} onChange={(e) => setVal(e.target.checked)} className="rounded-sm border-outline-variant text-primary" />
                    <span>{f.label}</span>
                  </label>
                );
              }
              if (f.type === 'select') {
                return <Select key={f.name} label={f.label} name={f.name} value={val} options={f.options} onChange={(e) => setVal(e.target.value)} />;
              }
              if (f.type === 'textarea') {
                return <Textarea key={f.name} label={f.label} name={f.name} value={val} onChange={(e) => setVal(e.target.value)} />;
              }
              return (
                <Input
                  key={f.name}
                  label={f.label}
                  name={f.name}
                  type={f.type === 'list' ? 'text' : f.type || 'text'}
                  required={f.required}
                  min={f.min}
                  max={f.max}
                  value={val}
                  onChange={(e) => setVal(e.target.value)}
                />
              );
            })}
          </form>
        ) : null}
      </Modal>
    </div>
  );
}
