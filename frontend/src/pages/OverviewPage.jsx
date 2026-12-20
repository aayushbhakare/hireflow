import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge, Button, Card, EmptyState, Icon, PageHeader, Skeleton, StatCard } from '../components/UI';
import { apiFetch, titleCase } from '../lib/api';
import { useAuth } from '../lib/auth';

export default function OverviewPage() {
  const { user } = useAuth();
  const [loading, setLoading] = useState(true);
  const [summary, setSummary] = useState({
    profile: null,
    resumes: [],
    preferences: null,
    portals: [],
    jobs: [],
    jobsTotal: 0,
    batch: null,
    quota: null,
    ai: null,
  });

  useEffect(() => {
    let active = true;
    async function load() {
      const [prof, resm, pref, port, jobs, batch, ai] = await Promise.all([
        apiFetch('/api/profile/'),
        apiFetch('/api/resumes/'),
        apiFetch('/api/preferences/'),
        apiFetch('/api/portals/'),
        apiFetch('/api/jobs/discovered/?page_size=5'),
        apiFetch('/api/jobs/batches/current/'),
        apiFetch('/api/ai/status/'),
      ]);
      if (!active) return;
      const resumesList = Array.isArray(resm.data) ? resm.data : resm.data?.results || [];
      const portalsList = Array.isArray(port.data) ? port.data : port.data?.results || [];
      const jobsList = jobs.data?.results || (Array.isArray(jobs.data) ? jobs.data : []);
      setSummary({
        profile: prof.ok ? prof.data : null,
        resumes: resumesList,
        preferences: pref.ok ? pref.data : null,
        portals: portalsList,
        jobs: jobsList,
        jobsTotal: jobs.data?.count ?? jobsList.length,
        batch: batch.ok ? batch.data?.batch || null : null,
        quota: batch.ok ? batch.data?.daily_quota || null : null,
        ai: ai.ok ? ai.data : null,
      });
      setLoading(false);
    }
    load();
    return () => { active = false; };
  }, []);

  if (loading) return <Skeleton rows={5} />;

  const connectedPortals = summary.portals.filter((p) => p.connection?.status === 'connected').length;
  const preferredResume = summary.resumes.find((r) => r.is_preferred);
  const firstName = summary.profile?.full_name?.split(' ')[0] || user?.email?.split('@')[0] || 'there';
  const profileChecks = [
    ['Personal details', Boolean(summary.profile?.full_name)],
    ['Skills listed', (summary.profile?.skills || []).length > 0],
    ['Education / experience', (summary.profile?.educations || []).length > 0 || (summary.profile?.experiences || []).length > 0],
    ['Resume uploaded', summary.resumes.length > 0],
    ['Preferences saved', Boolean(summary.preferences)],
  ];
  const completeCount = profileChecks.filter(([, ok]) => ok).length;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace Overview"
        title={`Welcome back, ${firstName}`}
        description="Review verified profile readiness, discovered roles, resume assets, portal health, and current batch quota."
        actions={
          <>
            <Link to="/jobs/discover"><Button icon="travel_explore">Discover Jobs</Button></Link>
            <Link to="/jobs/batches"><Button variant="secondary" icon="bolt">Batch Automation</Button></Link>
          </>
        }
      />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <StatCard label="Setup Readiness" value={`${completeCount}/${profileChecks.length}`} hint="Verified foundation steps" tone={completeCount === 5 ? 'verified' : 'primary'} icon="verified_user" />
        <StatCard label="Discovered Jobs" value={summary.jobsTotal} hint="Deduplicated opportunities" icon="work" />
        <StatCard label="Resumes" value={summary.resumes.length} hint={preferredResume ? `Default: ${preferredResume.title}` : 'No default set'} icon="description" />
        <StatCard
          label="Daily Batch Quota"
          value={summary.quota ? `${summary.quota.used_today} / ${summary.quota.max_per_day}` : '0 / 15'}
          hint={summary.batch ? `Batch: ${titleCase(summary.batch.status)}` : 'No active batch'}
          icon="bolt"
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
        {/* Recent opportunities */}
        <Card className="lg:col-span-7" padding="p-0">
          <div className="px-5 py-3.5 border-b border-surface-variant flex items-center justify-between gap-2">
            <h2 className="font-display text-[16px] font-semibold text-on-surface m-0">Recent Discovered Opportunities</h2>
            <Link to="/jobs/discover" className="text-[13px] font-medium text-primary hover:underline">View all</Link>
          </div>
          {summary.jobs.length === 0 ? (
            <div className="p-5">
              <EmptyState
                icon="travel_explore"
                title="No jobs discovered yet"
                description="Run a discovery scan from supported sources to populate evaluated opportunities."
                action={<Link to="/jobs/discover"><Button size="sm">Open Job Discovery</Button></Link>}
              />
            </div>
          ) : (
            <div className="divide-y divide-surface-variant">
              {summary.jobs.map((job) => (
                <div key={job.id} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 hover:bg-surface-low transition-colors">
                  <div className="min-w-0">
                    <p className="text-[14px] font-semibold text-on-surface m-0 truncate">{job.title}</p>
                    <p className="text-[12px] text-on-surface-variant m-0">
                      {job.company_name || 'Unknown company'} · {job.location || 'Location not specified'}
                    </p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {job.evaluation?.eligibility_status ? (
                      <Badge
                        tone={
                          job.evaluation.eligibility_status === 'eligible'
                            ? 'verified'
                            : job.evaluation.eligibility_status === 'ineligible'
                            ? 'error'
                            : 'warning'
                        }
                        dot
                      >
                        {titleCase(job.evaluation.eligibility_status)}
                      </Badge>
                    ) : (
                      <Badge tone="neutral">Not evaluated</Badge>
                    )}
                    <Link to={`/jobs/${job.id}/prepare`}>
                      <Button size="sm" variant="secondary">Prepare</Button>
                    </Link>
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        {/* Right column cards */}
        <div className="lg:col-span-5 space-y-4">
          <Card>
            <div className="flex items-center justify-between mb-3">
              <h2 className="font-display text-[16px] font-semibold text-on-surface m-0">Setup Checklist</h2>
              <Badge tone={completeCount === 5 ? 'verified' : 'primary'} mono>{completeCount}/5</Badge>
            </div>
            <ul className="space-y-2 m-0 p-0 list-none">
              {profileChecks.map(([label, ok]) => (
                <li key={label} className="flex items-center gap-2 text-[13px]">
                  <Icon name={ok ? 'check_circle' : 'radio_button_unchecked'} size={17} className={ok ? 'text-verified' : 'text-outline'} />
                  <span className={ok ? 'text-on-surface font-medium' : 'text-on-surface-variant'}>{label}</span>
                </li>
              ))}
            </ul>
            <div className="mt-4 pt-3 border-t border-surface-variant flex flex-wrap gap-2">
              <Link to="/profile"><Button size="sm" variant="secondary">Edit Profile</Button></Link>
              <Link to="/resumes"><Button size="sm" variant="secondary">Manage Resumes</Button></Link>
              <Link to="/preferences"><Button size="sm" variant="secondary">Preferences</Button></Link>
            </div>
          </Card>

          <Card>
            <div className="flex items-center justify-between mb-2">
              <h2 className="font-display text-[16px] font-semibold text-on-surface m-0">Portal &amp; AI Status</h2>
              <Link to="/portals" className="text-[12px] font-medium text-primary hover:underline">Manage</Link>
            </div>
            <div className="space-y-2 text-[13px]">
              <div className="flex items-center justify-between">
                <span className="text-on-surface-variant">Connected portals</span>
                <span className="font-mono font-semibold tabular-nums">{connectedPortals} / {summary.portals.length || 6}</span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-on-surface-variant">Primary AI provider</span>
                <Badge tone={summary.ai?.providers?.primary?.configured ? 'verified' : 'neutral'} mono>
                  {summary.ai?.providers?.primary?.configured ? `${titleCase(summary.ai.providers.primary.provider)} Ready` : 'Not Configured'}
                </Badge>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-on-surface-variant">Fallback provider</span>
                <Badge tone={summary.ai?.providers?.fallback?.configured ? 'verified' : 'neutral'} mono>
                  {summary.ai?.providers?.fallback?.configured ? `${titleCase(summary.ai.providers.fallback.provider)} Ready` : 'Optional'}
                </Badge>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
