import React, { useEffect, useState } from 'react';
import { Alert, Button, Card, Input, PageHeader, Select, Skeleton } from '../components/UI';
import { apiFetch, formatError } from '../lib/api';

const EMPLOYMENT_OPTIONS = [
  ['full_time', 'Full-time'],
  ['part_time', 'Part-time'],
  ['contract', 'Contract'],
  ['internship', 'Internship'],
  ['freelance', 'Freelance'],
];

const WORK_MODE_OPTIONS = [
  ['remote', 'Remote'],
  ['hybrid', 'Hybrid'],
  ['onsite', 'On-site'],
];

const toList = (s) => String(s || '').split(',').map((x) => x.trim()).filter(Boolean);
const fromList = (arr) => (Array.isArray(arr) ? arr.join(', ') : '');

export default function PreferencesPage() {
  const [exists, setExists] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState(null);
  const [form, setForm] = useState({
    target_roles: '',
    preferred_skills: '',
    preferred_industries: '',
    preferred_locations: '',
    excluded_companies: '',
    salary_min: '',
    salary_max: '',
    salary_currency: 'INR',
    experience_level: '',
    min_experience_years: '',
    max_experience_years: '',
    employment_types: [],
    work_modes: [],
    notice_period_days: '',
    is_active: true,
  });

  useEffect(() => {
    let active = true;
    apiFetch('/api/preferences/').then((res) => {
      if (!active) return;
      if (res.ok && res.data) {
        setExists(true);
        setForm({
          target_roles: fromList(res.data.target_roles),
          preferred_skills: fromList(res.data.preferred_skills),
          preferred_industries: fromList(res.data.preferred_industries),
          preferred_locations: fromList(res.data.preferred_locations),
          excluded_companies: fromList(res.data.excluded_companies),
          salary_min: res.data.salary_min ?? '',
          salary_max: res.data.salary_max ?? '',
          salary_currency: res.data.salary_currency || 'INR',
          experience_level: res.data.experience_level || '',
          min_experience_years: res.data.min_experience_years ?? '',
          max_experience_years: res.data.max_experience_years ?? '',
          employment_types: res.data.employment_types || [],
          work_modes: res.data.work_modes || [],
          notice_period_days: res.data.notice_period_days ?? '',
          is_active: Boolean(res.data.is_active),
        });
      }
      setLoading(false);
    });
    return () => { active = false; };
  }, []);

  function toggleMulti(field, val) {
    setForm((prev) => {
      const set = new Set(prev[field]);
      if (set.has(val)) set.delete(val);
      else set.add(val);
      return { ...prev, [field]: Array.from(set) };
    });
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setSaving(true);
    setMsg(null);
    const body = {
      target_roles: toList(form.target_roles),
      preferred_skills: toList(form.preferred_skills),
      preferred_industries: toList(form.preferred_industries),
      preferred_locations: toList(form.preferred_locations),
      excluded_companies: toList(form.excluded_companies),
      salary_min: form.salary_min === '' ? null : Number(form.salary_min),
      salary_max: form.salary_max === '' ? null : Number(form.salary_max),
      salary_currency: form.salary_currency,
      experience_level: form.experience_level,
      min_experience_years: form.min_experience_years === '' ? null : Number(form.min_experience_years),
      max_experience_years: form.max_experience_years === '' ? null : Number(form.max_experience_years),
      employment_types: form.employment_types,
      work_modes: form.work_modes,
      notice_period_days: form.notice_period_days === '' ? null : Number(form.notice_period_days),
      is_active: form.is_active,
    };
    try {
      const res = await apiFetch('/api/preferences/', { method: exists ? 'PATCH' : 'POST', body });
      if (!res.ok) {
        setMsg({ tone: 'error', text: formatError(res.data, 'Failed to save job preferences.') });
        return;
      }
      setExists(true);
      setMsg({ tone: 'success', text: 'Job preferences saved.' });
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <Skeleton rows={4} />;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Discovery & Search Controls"
        title="Job Preferences"
        description="Configure target roles, compensation expectations, skills, and search filters. Kept strictly separate from your verified Candidate Profile."
      />

      {msg ? <Alert tone={msg.tone} onDismiss={() => setMsg(null)}>{msg.text}</Alert> : null}

      <form onSubmit={handleSubmit} className="space-y-4">
        <Card>
          <h2 className="font-display text-[17px] font-semibold text-on-surface m-0 mb-4">Target Roles &amp; Experience</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Input
              label="Target Roles (comma-separated)"
              name="target_roles"
              value={form.target_roles}
              onChange={(e) => setForm({ ...form, target_roles: e.target.value })}
              placeholder="Backend Engineer, Django Developer"
            />
            <Select
              label="Experience Level"
              name="experience_level"
              value={form.experience_level}
              onChange={(e) => setForm({ ...form, experience_level: e.target.value })}
              options={[
                { value: '', label: 'Any / Not specified' },
                { value: 'fresher', label: 'Fresher (0-1 yrs)' },
                { value: 'junior', label: 'Junior (1-3 yrs)' },
                { value: 'mid', label: 'Mid-level (3-6 yrs)' },
                { value: 'senior', label: 'Senior (6-10 yrs)' },
                { value: 'lead', label: 'Lead / Staff (10+ yrs)' },
              ]}
            />
            <Input label="Min Experience (years)" type="number" min={0} max={50} value={form.min_experience_years} onChange={(e) => setForm({ ...form, min_experience_years: e.target.value })} />
            <Input label="Max Experience (years)" type="number" min={0} max={50} value={form.max_experience_years} onChange={(e) => setForm({ ...form, max_experience_years: e.target.value })} />
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-5 mt-5 pt-4 border-t border-surface-variant">
            <div>
              <span className="text-[13px] font-semibold text-on-surface block mb-2">Employment Types</span>
              <div className="flex flex-wrap gap-2">
                {EMPLOYMENT_OPTIONS.map(([val, lbl]) => (
                  <label key={val} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded border border-outline-variant bg-background text-[13px] cursor-pointer">
                    <input type="checkbox" checked={form.employment_types.includes(val)} onChange={() => toggleMulti('employment_types', val)} className="rounded-sm text-primary" />
                    <span>{lbl}</span>
                  </label>
                ))}
              </div>
            </div>
            <div>
              <span className="text-[13px] font-semibold text-on-surface block mb-2">Work Arrangements</span>
              <div className="flex flex-wrap gap-2">
                {WORK_MODE_OPTIONS.map(([val, lbl]) => (
                  <label key={val} className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded border border-outline-variant bg-background text-[13px] cursor-pointer">
                    <input type="checkbox" checked={form.work_modes.includes(val)} onChange={() => toggleMulti('work_modes', val)} className="rounded-sm text-primary" />
                    <span>{lbl}</span>
                  </label>
                ))}
              </div>
            </div>
          </div>
        </Card>

        <Card>
          <h2 className="font-display text-[17px] font-semibold text-on-surface m-0 mb-4">Compensation &amp; Skills</h2>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
            <Input label="Minimum Salary" type="number" min={0} value={form.salary_min} onChange={(e) => setForm({ ...form, salary_min: e.target.value })} />
            <Input label="Maximum Salary" type="number" min={0} value={form.salary_max} onChange={(e) => setForm({ ...form, salary_max: e.target.value })} />
            <Select
              label="Currency"
              value={form.salary_currency}
              onChange={(e) => setForm({ ...form, salary_currency: e.target.value })}
              options={['INR', 'USD', 'EUR', 'GBP', 'SGD', 'AED', 'CAD', 'AUD'].map((c) => ({ value: c, label: c }))}
            />
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mt-4">
            <Input label="Preferred Skills (comma-separated)" value={form.preferred_skills} onChange={(e) => setForm({ ...form, preferred_skills: e.target.value })} placeholder="Python, Django, PostgreSQL" />
            <Input label="Preferred Industries (comma-separated)" value={form.preferred_industries} onChange={(e) => setForm({ ...form, preferred_industries: e.target.value })} placeholder="FinTech, SaaS, Developer Tools" />
            <Input label="Excluded Companies (comma-separated)" value={form.excluded_companies} onChange={(e) => setForm({ ...form, excluded_companies: e.target.value })} />
            <Input label="Notice Period (days)" type="number" min={0} max={365} value={form.notice_period_days} onChange={(e) => setForm({ ...form, notice_period_days: e.target.value })} />
          </div>
        </Card>

        <Card>
          <h2 className="font-display text-[17px] font-semibold text-on-surface m-0 mb-2">Locations (Discovery Filter Only)</h2>
          <Alert tone="info" className="mb-4">
            Preferred locations are used strictly to filter job discovery searches and <strong>never</strong> affect suitability scoring, eligibility, or application priority.
          </Alert>
          <Input
            label="Preferred Locations (comma-separated)"
            value={form.preferred_locations}
            onChange={(e) => setForm({ ...form, preferred_locations: e.target.value })}
            placeholder="Bengaluru, Pune, Remote"
          />
          <label className="mt-4 inline-flex items-center gap-2 text-[13px] font-medium text-on-surface">
            <input type="checkbox" checked={form.is_active} onChange={(e) => setForm({ ...form, is_active: e.target.checked })} className="rounded-sm text-primary" />
            <span>Keep preferences active for discovery runs</span>
          </label>
        </Card>

        <div className="flex justify-end">
          <Button type="submit" loading={saving} icon="save" size="lg">Save Preferences</Button>
        </div>
      </form>
    </div>
  );
}
