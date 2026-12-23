import React from 'react';
import { Icon } from '../UI';

export const STORY_MODULES = [
  {
    id: 'discovery',
    num: '01',
    short: 'Discovery',
    eyebrow: 'MULTI-SOURCE DISCOVERY',
    tab: 'Discovery',
    url: 'hireflow.app/jobs/discover',
    title: 'Collect & deduplicate jobs from permitted sources.',
    description:
      'Pull normalized listings from Remotive and public ATS career boards like Greenhouse and Lever. Unsupported portals stay clearly labeled instead of faking automation.',
    chips: ['Deduplicated Listings', 'ATS Boards', 'Location Filter Only'],
  },
  {
    id: 'evaluation',
    num: '02',
    short: 'Evaluation',
    eyebrow: 'ELIGIBILITY & SCORING',
    tab: 'Evaluation',
    url: 'hireflow.app/jobs/evaluate',
    title: 'Mandatory eligibility kept separate from suitability.',
    description:
      'Every role gets an independent eligible, ineligible, or unknown check alongside a normalized 0–100 suitability score. Unknown requirements never auto-pass.',
    chips: ['3-State Eligibility', '11-Factor Score', 'Location Excluded'],
  },
  {
    id: 'resumes',
    num: '03',
    short: 'Resumes',
    eyebrow: 'RESUME LIBRARY & INTEL',
    tab: 'Resumes',
    url: 'hireflow.app/resumes',
    title: 'Parse, review, and confirm before updating your profile.',
    description:
      'Upload private PDF or DOCX resumes, review extracted facts side-by-side, and spot evidence-backed strengths and gaps without overwriting verified data silently.',
    chips: ['PDF & DOCX Library', 'Profile Confirmation', 'Grounded Intel'],
  },
  {
    id: 'preparation',
    num: '04',
    short: 'Preparation',
    eyebrow: 'APPLICATION PREPARATION',
    tab: 'Prep',
    url: 'hireflow.app/jobs/prepare',
    title: 'Grounded answers and individual sensitive approvals.',
    description:
      'Recommends the strongest resume from your library, maps verified fields, drafts truthful screening answers, and requires separate approval for every sensitive declaration.',
    chips: ['Tailored Drafts', 'Per-Declaration Approval', 'TXT / DOCX / PDF'],
  },
  {
    id: 'batches',
    num: '05',
    short: 'Batches',
    eyebrow: 'TWO-STAGE BATCH AUTOMATION',
    tab: 'Batches',
    url: 'hireflow.app/jobs/batches',
    title: 'Controlled Stage 1 runs with clean Stage 2 reports.',
    description:
      'Enforce daily and concurrency caps automatically. Review confirmed, uncertain, skipped, and remaining eligible jobs—with zero permanent application history tracking.',
    chips: ['Daily Quota Caps', 'Stage 2 Review', 'No Hidden History'],
  },
];

export const WORKFLOW_STEPS = [
  {
    num: '01',
    tag: 'PROFILE',
    title: 'Verify Your Profile & Resumes',
    body: 'Build your source-of-truth profile across education, skills, experience, projects, certifications, and languages. Extracted resume data waits for your explicit confirmation.',
    meta: 'Personal • Skills • Experience • Private PDF/DOCX',
    url: 'hireflow.app/profile',
    tab: 'Resumes',
    rows: [
      { label: 'Candidate Profile', value: 'Verified', state: 'done' },
      { label: 'Backend Resume v3.pdf', value: 'Default', state: 'done' },
      { label: 'Full-Stack Resume.docx', value: 'Ready', state: 'active' },
    ],
  },
  {
    num: '02',
    tag: 'PREFERENCES',
    title: 'Set Preferences & Sources',
    body: 'Choose target roles, compensation bands, experience level, and permitted discovery connectors. Location filters search results only—it never influences scoring.',
    meta: 'Target Roles • Remote/Hybrid • Location Filter Only',
    url: 'hireflow.app/preferences',
    tab: 'Discovery',
    rows: [
      { label: 'Target Roles', value: 'Backend, Full-Stack', state: 'done' },
      { label: 'Permitted Connectors', value: 'Remotive + ATS', state: 'done' },
      { label: 'Location Rule', value: 'Filter Only', state: 'active' },
    ],
  },
  {
    num: '03',
    tag: 'EVALUATE',
    title: 'Discover & Evaluate Fit',
    body: 'HireFlow normalizes job descriptions, preserves unknown salary or experience honestly, and separates mandatory eligibility checks from normalized suitability scores.',
    meta: 'Eligibility • Suitability 0–100 • Priority',
    url: 'hireflow.app/jobs/discover',
    tab: 'Evaluation',
    rows: [
      { label: 'Backend Engineer · Northstar', value: '92 / 100 · Eligible', state: 'done' },
      { label: 'Full-Stack Dev · Veridian', value: '84 / 100 · Eligible', state: 'active' },
      { label: 'Senior Rust · Arcadia', value: '79 / 100 · Ineligible', state: 'warn' },
    ],
  },
  {
    num: '04',
    tag: 'APPROVE',
    title: 'Prepare, Approve & Execute',
    body: 'Review mapped fields, edit answers, approve sensitive declarations individually, and authorize the exact SHA-256 payload hash before isolated worker execution.',
    meta: 'SHA-256 Hash • Isolated Worker • Explicit Evidence',
    url: 'hireflow.app/jobs/prepare',
    tab: 'Prep',
    rows: [
      { label: 'Sensitive Declarations', value: 'Approved Individually', state: 'done' },
      { label: 'SHA-256 Content Hash', value: 'Bound & Single-Use', state: 'done' },
      { label: 'Submission Proof', value: 'Evidence Required', state: 'active' },
    ],
  },
];

export const SCORING_STANDARDS = [
  {
    key: 'eligible',
    title: 'Eligible',
    badge: 'READY TO PREPARE',
    score: '92 / 100',
    pct: 92,
    tone: 'verified',
    role: 'Backend Developer • Northstar Cloud',
    summary:
      'All explicit mandatory requirements are verified against your candidate profile and confirmed resume facts.',
    tags: ['Python ✓', 'Django ✓', 'PostgreSQL ✓', '2+ yrs exp ✓'],
    note: 'Priority: High • Unknown salary kept as unknown',
  },
  {
    key: 'unknown',
    title: 'Unknown',
    badge: 'NEEDS REVIEW',
    score: '84 / 100',
    pct: 84,
    tone: 'warning',
    role: 'Full-Stack Engineer • Veridian Labs',
    summary:
      'An explicit requirement or work condition could not be verified from profile facts. HireFlow refuses to guess eligible.',
    tags: ['React ✓', 'Python ✓', 'Visa policy: ?', 'Salary: Unknown'],
    note: 'Priority: Review manually • Unknowns excluded from denominator',
  },
  {
    key: 'ineligible',
    title: 'Ineligible',
    badge: 'BLOCKED',
    score: '79 / 100',
    pct: 79,
    tone: 'error',
    role: 'Senior Systems Engineer • Arcadia',
    summary:
      'Even with strong skill overlap, failing a mandatory requirement marks the role ineligible and stops automatic execution.',
    tags: ['Skills overlap', '5+ yrs Rust: Unmet', 'Auto-apply blocked'],
    note: 'Priority: Not actionable • Prevents wasted or inaccurate applications',
  },
  {
    key: 'location',
    title: 'Location Excluded',
    badge: 'CORE INVARIANT',
    score: '80.94 == 80.94',
    pct: 100,
    tone: 'primary',
    role: 'Bengaluru vs New York • Identical Job',
    summary:
      'Location filters your discovery feed, but never alters eligibility, suitability score, priority, or resume recommendation hashes.',
    tags: ['Filter Only', 'Hash Invariant', 'Zero Location Bias'],
    note: 'Verified invariant: identical scores across cities',
  },
];

export function HeroScreen({ mobile = false }) {
  if (mobile) {
    return (
      <>
        <div className="rounded-lg bg-gradient-to-br from-[#0B1C30] via-[#122D58] to-[#0037B0] p-3 text-white">
          <div className="text-[8.5px] font-mono uppercase tracking-wider text-white/70">
            Verified Workspace
          </div>
          <div className="font-display text-[14px] font-bold mt-0.5 leading-tight">
            Backend Developer
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[9.5px]">
            <span className="text-white/80">Python • Django</span>
            <span className="px-1.5 py-0.5 rounded-sm bg-white/15 font-mono">DEMO</span>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <div className="rounded-md bg-surface-lowest border border-outline-variant p-2.5">
            <div className="text-[9px] font-mono uppercase text-on-surface-variant">Top Fit</div>
            <div className="font-display text-[18px] font-bold text-primary tabular-nums mt-0.5">92%</div>
            <div className="mt-1.5 h-1.5 rounded-full bg-surface-container overflow-hidden">
              <div className="h-full w-[92%] rounded-full bg-primary" />
            </div>
          </div>
          <div className="rounded-md bg-surface-lowest border border-outline-variant p-2.5">
            <div className="text-[9px] font-mono uppercase text-on-surface-variant">Eligible</div>
            <div className="font-display text-[18px] font-bold text-verified tabular-nums mt-0.5">2 / 3</div>
            <div className="mt-1.5 h-1.5 rounded-full bg-surface-container overflow-hidden">
              <div className="h-full w-[67%] rounded-full bg-verified" />
            </div>
          </div>
        </div>

        <div className="rounded-md bg-surface-lowest border border-outline-variant p-2.5 flex-1 flex flex-col gap-1.5">
          <div className="text-[9px] font-mono uppercase text-on-surface-variant tracking-wider">
            Evaluation Queue
          </div>
          {[
            ['Northstar Cloud', 'Eligible', '92', 'text-verified bg-verified-container'],
            ['Veridian Labs', 'Eligible', '84', 'text-verified bg-verified-container'],
            ['Arcadia Systems', 'Ineligible', '79', 'text-error bg-error-container'],
          ].map(([co, st, sc, cls]) => (
            <div
              key={co}
              className="flex items-center justify-between gap-1.5 px-2 py-1.5 rounded bg-background border border-surface-variant"
            >
              <span className="text-[10px] font-semibold text-on-surface truncate">{co}</span>
              <div className="flex items-center gap-1 shrink-0">
                <span className={`px-1.5 py-0.5 rounded-sm text-[8.5px] font-medium ${cls}`}>{st}</span>
                <span className="font-mono text-[9.5px] font-bold text-primary tabular-nums">{sc}</span>
              </div>
            </div>
          ))}
        </div>
      </>
    );
  }

  return (
    <div className="flex-1 grid grid-cols-12 gap-3 min-h-0">
      {/* Left column inside laptop */}
      <div className="col-span-8 flex flex-col gap-2.5 min-h-0">
        <div className="rounded-md bg-gradient-to-r from-[#0B1C30] via-[#102A52] to-[#0037B0] p-3.5 text-white flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="text-[9px] font-mono uppercase tracking-[0.06em] text-white/70">
              Verified Candidate Track
            </div>
            <div className="font-display text-[15px] font-bold leading-snug mt-0.5 truncate">
              Backend Developer • Full-Stack
            </div>
            <div className="mt-2 flex flex-wrap gap-1">
              {['Python', 'Django', 'PostgreSQL'].map((s) => (
                <span key={s} className="px-1.5 py-0.5 rounded-sm bg-white/15 text-[9px] font-mono">
                  {s}
                </span>
              ))}
            </div>
          </div>
          <div className="text-right shrink-0">
            <div className="text-[8.5px] font-mono text-white/70">Location Rule</div>
            <div className="font-display text-[14px] font-bold">Filter Only</div>
            <div className="text-[8.5px] text-white/70">Excluded from score</div>
          </div>
        </div>

        <div className="grid grid-cols-3 gap-2">
          {[
            ['Discovered', '14', '68%', 'bg-primary'],
            ['Eligible', '02', '67%', 'bg-verified'],
            ['Quota Left', '15', '100%', 'bg-primary-container'],
          ].map(([lbl, val, w, bar]) => (
            <div key={lbl} className="rounded bg-surface-lowest border border-outline-variant p-2.5">
              <div className="text-[8.5px] font-mono uppercase text-on-surface-variant">{lbl}</div>
              <div className="font-display text-[17px] font-bold text-on-surface tabular-nums mt-0.5">
                {val}
              </div>
              <div className="mt-1.5 h-1.5 rounded-full bg-surface-container overflow-hidden">
                <div className={`h-full rounded-full ${bar}`} style={{ width: w }} />
              </div>
            </div>
          ))}
        </div>

        <div className="flex-1 rounded bg-surface-lowest border border-outline-variant p-2.5 flex flex-col justify-between min-h-0">
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-mono font-semibold uppercase tracking-wider text-on-surface-variant">
              Current Evaluation Queue
            </span>
            <span className="text-[9px] font-mono text-primary">No hidden history</span>
          </div>
          <div className="space-y-1.5 mt-1.5">
            {[
              ['Backend Developer · Northstar Cloud', 'Eligible', '92/100', 'bg-verified-container text-on-verified-container'],
              ['Full-Stack Engineer · Veridian Labs', 'Eligible', '84/100', 'bg-verified-container text-on-verified-container'],
              ['Senior Systems · Arcadia Systems', 'Ineligible', '79/100', 'bg-error-container text-on-error-container'],
            ].map(([name, st, score, cls]) => (
              <div
                key={name}
                className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-sm bg-background border border-surface-variant text-[9.5px]"
              >
                <span className="font-medium text-on-surface truncate">{name}</span>
                <div className="flex items-center gap-1.5 shrink-0">
                  <span className={`px-1.5 py-0.5 rounded-sm font-medium ${cls}`}>{st}</span>
                  <span className="font-mono font-semibold text-primary tabular-nums">{score}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Right column inside laptop */}
      <div className="col-span-4 flex flex-col gap-2.5 min-h-0">
        <div className="rounded-md bg-surface-lowest border border-outline-variant p-3">
          <div className="flex items-center gap-1 text-[9px] font-mono uppercase text-primary font-semibold">
            <Icon name="verified_user" size={12} />
            Safety Guard
          </div>
          <p className="text-[9.5px] text-on-surface-variant mt-1 mb-2 leading-snug">
            SHA-256 hash locks approval to the exact prepared payload.
          </p>
          <div className="rounded bg-[#0B1C30] text-white px-2.5 py-2 font-mono text-[9px] text-center tracking-wider">
            hash: a8f3…91c4 ✓
          </div>
        </div>

        <div className="flex-1 rounded-md bg-surface-lowest border border-outline-variant p-3 flex flex-col gap-1.5">
          <div className="text-[9px] font-mono uppercase text-on-surface-variant font-semibold">
            Active Modules
          </div>
          {[
            ['travel_explore', 'Job Discovery', 'Remotive + ATS'],
            ['folder_open', 'Resume Library', 'PDF / DOCX'],
            ['fact_check', 'JD Analysis', 'Evidence checks'],
            ['bolt', 'Batch Stage 1/2', 'Quota capped'],
          ].map(([icon, title, sub]) => (
            <div key={title} className="flex items-center justify-between gap-1 text-[9px] py-0.5">
              <span className="flex items-center gap-1.5 font-medium text-on-surface truncate">
                <Icon name={icon} size={12} className="text-primary" />
                {title}
              </span>
              <span className="font-mono text-[8px] text-on-surface-variant shrink-0">{sub}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function FeatureModuleScreen({ module, mobile = false }) {
  if (module.id === 'discovery') {
    const items = [
      ['Remotive Remote Jobs', 'Official API', 'Active', 'verified'],
      ['Company Career Boards', 'Greenhouse / Lever', 'Active', 'verified'],
      ['Naukri', 'Session-Assisted', 'Optional', 'warning'],
      ['LinkedIn / Indeed', 'Unsupported', 'Disabled', 'neutral'],
    ];
    return (
      <div className="flex-1 flex flex-col gap-2 min-h-0">
        <div className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="font-display text-[12px] font-bold text-on-surface truncate">Permitted Connectors</div>
            <div className="text-[9px] text-on-surface-variant">Honest capabilities • No fake auto-apply</div>
          </div>
          <span className="px-1.5 py-0.5 rounded-sm bg-surface-low text-primary font-mono text-[8.5px] font-semibold shrink-0">
            Filter: Remote
          </span>
        </div>
        <div className={`grid ${mobile ? 'grid-cols-1 gap-1.5' : 'grid-cols-2 gap-2'} flex-1 min-h-0`}>
          {items.map(([name, method, state, tone]) => {
            const badgeCls =
              tone === 'verified'
                ? 'bg-verified-container text-on-verified-container'
                : tone === 'warning'
                ? 'bg-warning-container text-on-warning-container'
                : 'bg-surface-container text-on-surface-variant';
            return (
              <div
                key={name}
                className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex flex-col justify-between"
              >
                <div className="flex items-start justify-between gap-2">
                  <span className="text-[10.5px] font-semibold text-on-surface leading-tight">{name}</span>
                  <span className={`px-1.5 py-0.5 rounded-sm text-[8px] font-mono shrink-0 ${badgeCls}`}>{state}</span>
                </div>
                <div className="text-[9px] font-mono text-on-surface-variant mt-1.5">{method}</div>
              </div>
            );
          })}
        </div>
      </div>
    );
  }

  if (module.id === 'evaluation') {
    return (
      <div className="flex-1 flex flex-col gap-2 min-h-0">
        <div className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="font-display text-[12px] font-bold text-on-surface">Backend Developer</div>
            <div className="text-[9px] text-on-surface-variant">Northstar Cloud • Location excluded from score</div>
          </div>
          <span className="font-display text-[18px] font-bold text-primary tabular-nums shrink-0">92%</span>
        </div>
        <div className={`grid ${mobile ? 'grid-cols-1 gap-1.5' : 'grid-cols-2 gap-2'} flex-1 min-h-0`}>
          {[
            ['Required Skills', 'Python, Django, SQL', '100%', 'bg-verified'],
            ['Experience Match', '3+ yrs verified', '88%', 'bg-primary'],
            ['Education / Certs', 'B.Tech CS verified', '90%', 'bg-primary'],
            ['Missing Info', 'Compensation unknown', 'Excluded', 'bg-outline-variant'],
          ].map(([k, v, pct, bar]) => (
            <div key={k} className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex flex-col justify-between">
              <div className="flex items-center justify-between gap-1">
                <span className="text-[10px] font-semibold text-on-surface">{k}</span>
                <span className="font-mono text-[9px] text-primary font-semibold">{pct}</span>
              </div>
              <div className="text-[8.5px] text-on-surface-variant mt-0.5">{v}</div>
              <div className="mt-1.5 h-1.5 rounded-full bg-surface-container overflow-hidden">
                <div className={`h-full rounded-full ${bar}`} style={{ width: pct.includes('%') ? pct : '35%' }} />
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (module.id === 'resumes') {
    return (
      <div className="flex-1 flex flex-col gap-2 min-h-0">
        <div className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex items-center justify-between gap-2">
          <div>
            <div className="font-display text-[12px] font-bold text-on-surface">Resume Library &amp; Review</div>
            <div className="text-[9px] text-on-surface-variant">Private storage • Original files untouched</div>
          </div>
          <span className="px-1.5 py-0.5 rounded-sm bg-verified-container text-on-verified-container font-mono text-[8px] whitespace-nowrap shrink-0">
            User Confirmed
          </span>
        </div>
        <div className="space-y-1.5 flex-1">
          {[
            ['Backend_Engineer_2026.pdf', 'Recommended for Northstar', 'Default', 'bg-primary text-white'],
            ['FullStack_Projects.docx', 'Extracted • Pending confirm', 'Review', 'bg-warning-container text-on-warning-container'],
            ['AI Resume Intelligence', 'Evidence-backed gaps flagged', 'Advisory', 'bg-surface-container text-on-surface-variant'],
          ].map(([title, sub, tag, cls]) => (
            <div
              key={title}
              className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex items-center justify-between gap-2"
            >
              <div className="min-w-0">
                <div className="text-[10px] font-semibold text-on-surface truncate">{title}</div>
                <div className="text-[8.5px] text-on-surface-variant truncate">{sub}</div>
              </div>
              <span className={`px-1.5 py-0.5 rounded-sm font-mono text-[8px] shrink-0 ${cls}`}>{tag}</span>
            </div>
          ))}
        </div>
      </div>
    );
  }

  if (module.id === 'preparation') {
    return (
      <div className="flex-1 flex flex-col gap-2 min-h-0">
        <div className="rounded bg-[#0B1C30] text-white p-2.5 flex items-center justify-between gap-2">
          <div>
            <div className="text-[8.5px] font-mono uppercase text-white/65">Content-Hash Authorization</div>
            <div className="font-mono text-[10px] text-white mt-0.5">sha256: 7e4d9a…02bc</div>
          </div>
          <span className="px-1.5 py-0.5 rounded-sm bg-verified text-white font-mono text-[8px]">BOUND</span>
        </div>
        <div className="space-y-1.5 flex-1">
          {[
            ['Selected Resume', 'Backend_Engineer_2026.pdf', 'Approved'],
            ['Screening Answer #1', 'Grounded in verified Django role', 'Approved'],
            ['Work Authorization', 'Sensitive declaration check', 'Needs You'],
          ].map(([k, v, st]) => (
            <div
              key={k}
              className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex items-center justify-between gap-2"
            >
              <div className="min-w-0">
                <div className="text-[10px] font-semibold text-on-surface">{k}</div>
                <div className="text-[8.5px] text-on-surface-variant truncate">{v}</div>
              </div>
              <span
                className={`px-1.5 py-0.5 rounded-sm font-mono text-[8px] shrink-0 ${
                  st === 'Approved'
                    ? 'bg-verified-container text-on-verified-container'
                    : 'bg-warning-container text-on-warning-container'
                }`}
              >
                {st}
              </span>
            </div>
          ))}
        </div>
      </div>
    );
  }

  // Batches
  return (
    <div className="flex-1 flex flex-col gap-2 min-h-0">
      <div className="grid grid-cols-3 gap-1.5">
        {[
          ['Discovered', '14', 'text-on-surface'],
          ['Confirmed', '02', 'text-verified'],
          ['Uncertain', '01', 'text-warning'],
        ].map(([l, v, c]) => (
          <div key={l} className="rounded bg-surface-lowest border border-outline-variant p-2 text-center">
            <div className="text-[8px] font-mono uppercase text-on-surface-variant">{l}</div>
            <div className={`font-display text-[16px] font-bold tabular-nums ${c}`}>{v}</div>
          </div>
        ))}
      </div>
      <div className="rounded bg-surface-lowest border border-outline-variant p-2.5 flex-1 flex flex-col justify-between gap-1.5">
        <div className="text-[9px] font-mono uppercase text-on-surface-variant font-semibold">
          Stage 2 Decision Actions
        </div>
        {[
          ['Apply Selected', 'Revalidates hash & quota', 'text-primary bg-surface-low'],
          ['Paused Uncertain', 'Blind retries blocked', 'text-warning bg-warning-container'],
          ['Expires Automatically', 'Zero hiring-stage history', 'text-on-surface-variant bg-surface-container'],
        ].map(([t, s, cls]) => (
          <div key={t} className="flex items-center justify-between gap-2 px-2 py-1.5 rounded bg-background border border-surface-variant">
            <span className="text-[9.5px] font-semibold text-on-surface">{t}</span>
            <span className={`px-1.5 py-0.5 rounded-sm font-mono text-[8px] shrink-0 ${cls}`}>{s}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function WorkflowScreen({ stepIdx, mobile = false }) {
  const step = WORKFLOW_STEPS[stepIdx];
  return (
    <div className="flex-1 flex flex-col gap-2 min-h-0">
      <div className={`grid ${mobile ? 'grid-cols-4 gap-1' : 'grid-cols-4 gap-1.5'}`}>
        {WORKFLOW_STEPS.map((s, i) => (
          <div
            key={s.num}
            className={`rounded-sm border px-1.5 py-1.5 transition-colors ${
              i === stepIdx
                ? 'bg-[#0B1C30] border-[#0B1C30] text-white'
                : i < stepIdx
                ? 'bg-surface-low border-primary/25 text-primary'
                : 'bg-surface-lowest border-outline-variant text-on-surface-variant'
            }`}
          >
            <div className="font-mono text-[8.5px] font-semibold">{s.num}</div>
            {!mobile && <div className="text-[9px] font-medium truncate mt-0.5">{s.tag}</div>}
          </div>
        ))}
      </div>

      <div className="flex-1 rounded-md bg-surface-lowest border border-outline-variant p-3 flex flex-col justify-between gap-2">
        <div>
          <div className="text-[8.5px] font-mono uppercase tracking-wider text-primary font-semibold">
            Workflow Step {step.num}
          </div>
          <div className="font-display text-[14px] font-bold text-on-surface mt-0.5 leading-snug">
            {step.title}
          </div>
          <div className="text-[9px] text-on-surface-variant mt-1">{step.meta}</div>
        </div>

        <div className="space-y-1.5">
          {step.rows.map((r) => (
            <div
              key={r.label}
              className="flex items-center justify-between gap-2 rounded bg-background border border-surface-variant px-2.5 py-1.5"
            >
              <span className="text-[9.5px] font-medium text-on-surface truncate">{r.label}</span>
              <span
                className={`px-1.5 py-0.5 rounded-sm font-mono text-[8.5px] shrink-0 ${
                  r.state === 'done'
                    ? 'bg-verified-container text-on-verified-container'
                    : r.state === 'warn'
                    ? 'bg-error-container text-on-error-container'
                    : 'bg-secondary-container text-primary'
                }`}
              >
                {r.value}
              </span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

export function ScoringScreen({ activeKey, mobile = false }) {
  const active = SCORING_STANDARDS.find((s) => s.key === activeKey) || SCORING_STANDARDS[0];
  const barCls =
    active.tone === 'verified'
      ? 'bg-verified'
      : active.tone === 'warning'
      ? 'bg-warning'
      : active.tone === 'error'
      ? 'bg-error'
      : 'bg-primary';
  const badgeCls =
    active.tone === 'verified'
      ? 'bg-verified-container text-on-verified-container'
      : active.tone === 'warning'
      ? 'bg-warning-container text-on-warning-container'
      : active.tone === 'error'
      ? 'bg-error-container text-on-error-container'
      : 'bg-secondary-container text-primary';

  return (
    <div className="flex-1 flex flex-col gap-2 min-h-0">
      {!mobile && (
        <div className="grid grid-cols-4 gap-1.5">
          {SCORING_STANDARDS.map((s) => (
            <div
              key={s.key}
              className={`rounded border px-2 py-1.5 transition-colors duration-300 ${
                s.key === active.key
                  ? 'bg-[#0B1C30] border-[#0B1C30] text-white'
                  : 'bg-surface-lowest border-outline-variant text-on-surface'
              }`}
            >
              <div className="text-[9.5px] font-semibold truncate">{s.title}</div>
              <div className={`font-mono text-[8px] mt-0.5 ${s.key === active.key ? 'text-white/75' : 'text-on-surface-variant'}`}>
                {s.badge}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="flex-1 rounded-md bg-surface-lowest border border-outline-variant p-3.5 flex flex-col justify-between gap-2.5">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <span className={`inline-block px-1.5 py-0.5 rounded-sm font-mono text-[8px] font-semibold ${badgeCls}`}>
              {active.badge}
            </span>
            <h4 className="font-display text-[15px] font-bold text-on-surface mt-1.5 leading-tight">
              {active.role}
            </h4>
            <p className="text-[10px] text-on-surface-variant mt-1 leading-relaxed m-0">
              {active.summary}
            </p>
          </div>
          {!mobile && (
            <div className="shrink-0 rounded bg-background border border-surface-variant px-2.5 py-1.5 text-right">
              <div className="text-[8px] font-mono uppercase text-on-surface-variant">Outcome</div>
              <div className="font-mono text-[12px] font-bold text-primary tabular-nums">{active.score}</div>
            </div>
          )}
        </div>

        <div>
          <div className="flex items-center justify-between text-[9px] font-mono text-on-surface-variant mb-1">
            <span>Normalized Evaluation Signal</span>
            <span className="font-semibold text-on-surface">{active.score}</span>
          </div>
          <div className="h-2 rounded-full bg-surface-container overflow-hidden">
            <div className={`h-full rounded-full transition-all duration-300 ${barCls}`} style={{ width: `${active.pct}%` }} />
          </div>
        </div>

        <div className="flex flex-wrap gap-1.5">
          {active.tags.map((t) => (
            <span
              key={t}
              className="px-2 py-0.5 rounded-full bg-surface-low border border-outline-variant/60 text-[9px] font-medium text-on-surface"
            >
              {t}
            </span>
          ))}
        </div>
        <div className="text-[8.5px] font-mono text-on-surface-variant">{active.note}</div>
      </div>
    </div>
  );
}

export function SafetyPreviewScreen({ mobile = false }) {
  return (
    <div className="flex-1 flex flex-col gap-2 min-h-0">
      <div className="rounded-md bg-[#0B1C30] text-white p-3">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[8.5px] font-mono uppercase text-white/70">Single-Use Authorization</span>
          <span className="px-1.5 py-0.5 rounded-sm bg-verified text-white font-mono text-[8px]">ACTIVE</span>
        </div>
        <div className="font-mono text-[10.5px] mt-1 break-all text-white/95">
          SHA-256: 7e4d9a2b8f…c9102bc
        </div>
        <div className="text-[8.5px] text-white/65 mt-1">
          Any edit to answers or resume resets this hash immediately.
        </div>
      </div>

      <div className={`flex-1 rounded-md bg-surface-lowest border border-outline-variant p-3 flex flex-col justify-between gap-1.5`}>
        {[
          ['Work Authorization', 'Explicit approval required', true],
          ['Visa Sponsorship', 'Cannot be inferred by AI', true],
          ['Uncertain Outcome', 'Never retried blindly', false],
          ['Application History', 'Not stored permanently', false],
        ].map(([title, sub, warn]) => (
          <div
            key={title}
            className="flex items-center justify-between gap-2 px-2 py-1.5 rounded bg-background border border-surface-variant"
          >
            <div className="min-w-0">
              <div className="text-[9.5px] font-semibold text-on-surface truncate">{title}</div>
              {!mobile && <div className="text-[8px] text-on-surface-variant truncate">{sub}</div>}
            </div>
            <Icon
              name={warn ? 'gpp_maybe' : 'verified_user'}
              size={15}
              className={warn ? 'text-warning' : 'text-verified'}
            />
          </div>
        ))}
      </div>
    </div>
  );
}
