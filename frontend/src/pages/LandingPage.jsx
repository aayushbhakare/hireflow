import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { BrandMark } from '../components/AppShell';
import { Badge, Button, Card, Icon } from '../components/UI';

const PREVIEW_ROWS = [
  {
    role: 'Backend Developer',
    company: 'Northstar Cloud',
    eligibility: 'Eligible',
    tone: 'verified',
    score: '92/100',
    priority: 'High priority',
    resume: 'Backend Developer Resume',
    note: 'Matches required Python, Django, and PostgreSQL skills. Location kept separate from scoring.',
  },
  {
    role: 'Full-Stack Engineer',
    company: 'Veridian Labs',
    eligibility: 'Eligible',
    tone: 'verified',
    score: '84/100',
    priority: 'Medium priority',
    resume: 'Full-Stack Resume',
    note: 'Compensation not stated in listing (kept as unknown). Provisional score ready for review.',
  },
  {
    role: 'Senior Systems Engineer',
    company: 'Arcadia Systems',
    eligibility: 'Ineligible',
    tone: 'error',
    score: '79/100',
    priority: 'Not actionable',
    resume: 'Backend Developer Resume',
    note: 'Mandatory requirement unmet: 5+ years production Rust required.',
  },
];

const PROBLEMS = [
  {
    icon: 'layers',
    title: 'Too many fragmented portals',
    body: 'Searching across career boards and aggregator feeds repeats the same listings with missing salary and experience details.',
  },
  {
    icon: 'rule',
    title: 'Unclear job eligibility and fit',
    body: 'Keyword overlap hides mandatory requirements. A role can match skills while failing experience or qualification criteria.',
  },
  {
    icon: 'edit_note',
    title: 'Repetitive, risky applications',
    body: 'Re-uploading resumes and retyping answers invites mistakes or unapproved submissions when automation lacks guardrails.',
  },
];

const FEATURES = [
  {
    icon: 'travel_explore',
    title: 'Multi-Source Job Discovery',
    body: 'Collect and deduplicate listings from permitted APIs and public ATS career boards like Greenhouse and Lever.',
  },
  {
    icon: 'fact_check',
    title: 'Independent Eligibility & Scoring',
    body: 'Evaluates mandatory eligibility separately from normalized 11-factor suitability scores and location-free priority.',
  },
  {
    icon: 'folder_open',
    title: 'Resume Library & Intelligence',
    body: 'Parse PDF/DOCX resumes, review extracted facts before updating your verified profile, and spot evidence-backed gaps.',
  },
  {
    icon: 'auto_fix_high',
    title: 'Grounded Application Preparation',
    body: 'Recommends the strongest resume, drafts grounded screening answers, and requires approval for every sensitive declaration.',
  },
  {
    icon: 'verified_user',
    title: 'Hash-Bound Submission Safety',
    body: 'Binds execution authorization to an exact SHA-256 content hash. Any edit invalidates approval before submission.',
  },
  {
    icon: 'bolt',
    title: 'Two-Stage Batch Automation',
    body: 'Automate high-priority eligible roles within daily and concurrency caps, then review remaining jobs in Stage 2.',
  },
];

const STEPS = [
  {
    num: '01',
    title: 'Verify your profile & resumes',
    body: 'Maintain your source-of-truth profile across education, skills, experience, projects, certifications, and languages.',
  },
  {
    num: '02',
    title: 'Set preferences & sources',
    body: 'Choose target roles, compensation, experience level, and permitted discovery sources. Location filters search only.',
  },
  {
    num: '03',
    title: 'Discover & evaluate fit',
    body: 'Normalize listings, preserve unknown fields honestly, and rank roles by eligibility, suitability, and priority.',
  },
  {
    num: '04',
    title: 'Prepare, approve & execute',
    body: 'Review mapped fields and sensitive declarations, authorize exact payloads, and verify explicit confirmation evidence.',
  },
];

export default function LandingPage() {
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [mobileMenu, setMobileMenu] = useState(false);
  const activeJob = PREVIEW_ROWS[selectedIdx];

  return (
    <div className="min-h-screen bg-background text-on-surface flex flex-col">
      {/* Header */}
      <header className="sticky top-0 z-40 h-16 bg-surface-lowest border-b border-outline-variant">
        <div className="max-w-[1280px] mx-auto h-full px-4 sm:px-6 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2.5">
            <BrandMark size={28} />
            <span className="font-display text-[19px] font-bold tracking-[-0.02em] text-on-surface">HireFlow</span>
          </Link>

          <nav className="hidden md:flex items-center gap-6 text-[13px] font-medium text-on-surface-variant" aria-label="Landing navigation">
            <a href="#features" className="hover:text-on-surface">Features</a>
            <a href="#how-it-works" className="hover:text-on-surface">How It Works</a>
            <a href="#preview" className="hover:text-on-surface">Workspace Preview</a>
            <a href="#why-hireflow" className="hover:text-on-surface">Why HireFlow</a>
          </nav>

          <div className="hidden md:flex items-center gap-2">
            <Link to="/login" className="px-3.5 py-2 rounded border border-outline-variant bg-surface-lowest text-[13px] font-medium text-on-surface hover:bg-surface-low">
              Sign In
            </Link>
            <Link to="/register" className="px-4 py-2 rounded border border-primary bg-primary text-[13px] font-medium text-on-primary hover:bg-primary-container">
              Get Started
            </Link>
          </div>

          <button
            type="button"
            onClick={() => setMobileMenu((v) => !v)}
            aria-label="Toggle menu"
            className="md:hidden w-9 h-9 rounded border border-outline-variant flex items-center justify-center text-on-surface"
          >
            <Icon name={mobileMenu ? 'close' : 'menu'} size={20} />
          </button>
        </div>

        {mobileMenu ? (
          <div className="md:hidden bg-surface-lowest border-b border-outline-variant px-4 py-4 flex flex-col gap-3">
            <a href="#features" onClick={() => setMobileMenu(false)} className="text-[14px] font-medium text-on-surface">Features</a>
            <a href="#how-it-works" onClick={() => setMobileMenu(false)} className="text-[14px] font-medium text-on-surface">How It Works</a>
            <a href="#preview" onClick={() => setMobileMenu(false)} className="text-[14px] font-medium text-on-surface">Workspace Preview</a>
            <a href="#why-hireflow" onClick={() => setMobileMenu(false)} className="text-[14px] font-medium text-on-surface">Why HireFlow</a>
            <div className="flex gap-2 pt-2 border-t border-surface-variant">
              <Link to="/login" className="flex-1 text-center px-3 py-2 rounded border border-outline-variant text-[13px] font-medium">Sign In</Link>
              <Link to="/register" className="flex-1 text-center px-3 py-2 rounded bg-primary text-on-primary text-[13px] font-medium">Get Started</Link>
            </div>
          </div>
        ) : null}
      </header>

      {/* Section 1: Hero */}
      <section className="max-w-[1280px] mx-auto w-full px-4 sm:px-6 py-14 lg:py-20 grid grid-cols-1 lg:grid-cols-12 gap-10 items-center">
        <div className="lg:col-span-6 space-y-5">
          <Badge tone="primary" mono>
            EXPLICIT USER CONTROL • NO AUTO-GUESSING
          </Badge>
          <h1 className="font-display text-[34px] sm:text-[44px] leading-[1.1] font-bold tracking-[-0.03em] text-on-surface m-0">
            Your Next Opportunity Starts Here.
          </h1>
          <p className="text-[15px] sm:text-[16px] leading-[1.6] text-on-surface-variant m-0 max-w-xl">
            HireFlow discovers relevant jobs across permitted sources, separates eligibility from suitability scoring,
            prepares truthful application packages from your verified profile, and submits only with your approval.
          </p>
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Link to="/register">
              <Button size="lg" icon="arrow_forward">Get Started Free</Button>
            </Link>
            <a
              href="#how-it-works"
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded border border-outline-variant bg-surface-lowest text-[14px] font-medium text-on-surface hover:bg-surface-low"
            >
              How It Works
            </a>
          </div>
          <div className="flex flex-wrap gap-x-5 gap-y-2 pt-2 text-[12px] font-mono text-on-surface-variant">
            <span className="flex items-center gap-1.5"><Icon name="check_circle" size={15} className="text-verified" /> Location excluded from scoring</span>
            <span className="flex items-center gap-1.5"><Icon name="check_circle" size={15} className="text-verified" /> SHA-256 content-hash approvals</span>
            <span className="flex items-center gap-1.5"><Icon name="check_circle" size={15} className="text-verified" /> Zero persistent history tracking</span>
          </div>
        </div>

        <div className="lg:col-span-6">
          <div className="bg-surface-lowest border border-outline-variant rounded-md overflow-hidden shadow-overlay">
            <div className="px-4 py-2.5 border-b border-surface-variant bg-surface-low flex items-center justify-between">
              <span className="font-mono text-[12px] font-medium text-on-surface-variant">Evaluation Queue Preview</span>
              <Badge tone="neutral" mono>DEMO DATA</Badge>
            </div>
            <div className="divide-y divide-surface-variant">
              {PREVIEW_ROWS.map((row) => (
                <div key={row.role} className="px-4 py-3.5 flex items-center justify-between gap-3">
                  <div className="min-w-0">
                    <h2 className="text-[14px] font-semibold text-on-surface m-0 truncate">{row.role}</h2>
                    <p className="text-[12px] text-on-surface-variant m-0">{row.company} · {row.resume}</p>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <Badge tone={row.tone} dot>{row.eligibility}</Badge>
                    <span className="font-mono text-[13px] font-semibold text-primary tabular-nums">{row.score}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Section 2: Problem Statement */}
      <section className="bg-surface-lowest border-y border-surface-variant">
        <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-14">
          <div className="max-w-2xl mb-8">
            <p className="font-mono text-[12px] uppercase tracking-[0.05em] text-primary mb-1">The Problem</p>
            <h2 className="font-display text-[26px] sm:text-[30px] font-bold tracking-[-0.02em] text-on-surface m-0">
              Job Hunting Shouldn&apos;t Feel Like a Full-Time Job.
            </h2>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
            {PROBLEMS.map((p) => (
              <Card key={p.title}>
                <div className="w-9 h-9 rounded bg-surface-low text-primary flex items-center justify-center mb-3">
                  <Icon name={p.icon} size={20} />
                </div>
                <h3 className="font-display text-[17px] font-semibold text-on-surface m-0 mb-1.5">{p.title}</h3>
                <p className="text-[13px] leading-[1.6] text-on-surface-variant m-0">{p.body}</p>
              </Card>
            ))}
          </div>
        </div>
      </section>

      {/* Section 3: Core Features */}
      <section id="features" className="max-w-[1280px] mx-auto w-full px-4 sm:px-6 py-14">
        <div className="max-w-2xl mb-8">
          <p className="font-mono text-[12px] uppercase tracking-[0.05em] text-primary mb-1">Capabilities</p>
          <h2 className="font-display text-[26px] sm:text-[30px] font-bold tracking-[-0.02em] text-on-surface m-0">
            Everything You Need to Apply Smarter.
          </h2>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {FEATURES.map((f) => (
            <Card key={f.title}>
              <div className="w-9 h-9 rounded bg-surface-low text-primary flex items-center justify-center mb-3">
                <Icon name={f.icon} size={20} />
              </div>
              <h3 className="font-display text-[16px] font-semibold text-on-surface m-0 mb-1.5">{f.title}</h3>
              <p className="text-[13px] leading-[1.6] text-on-surface-variant m-0">{f.body}</p>
            </Card>
          ))}
        </div>
      </section>

      {/* Section 4: How It Works */}
      <section id="how-it-works" className="bg-surface-lowest border-y border-surface-variant">
        <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-14">
          <div className="max-w-2xl mb-8">
            <p className="font-mono text-[12px] uppercase tracking-[0.05em] text-primary mb-1">Workflow</p>
            <h2 className="font-display text-[26px] sm:text-[30px] font-bold tracking-[-0.02em] text-on-surface m-0">
              From Job Discovery to Verified Submission in Four Steps.
            </h2>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            {STEPS.map((s) => (
              <div key={s.num} className="bg-background border border-outline-variant rounded-md p-5">
                <span className="font-mono text-[13px] font-semibold text-primary">{s.num}</span>
                <h3 className="font-display text-[16px] font-semibold text-on-surface mt-2 mb-1.5">{s.title}</h3>
                <p className="text-[13px] leading-[1.6] text-on-surface-variant m-0">{s.body}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Section 5: Interactive Preview */}
      <section id="preview" className="max-w-[1280px] mx-auto w-full px-4 sm:px-6 py-14">
        <div className="max-w-2xl mb-6">
          <p className="font-mono text-[12px] uppercase tracking-[0.05em] text-primary mb-1">Workspace Preview</p>
          <h2 className="font-display text-[26px] sm:text-[30px] font-bold tracking-[-0.02em] text-on-surface m-0">
            Your Job Search, Organized in One Place.
          </h2>
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-4">
          <div className="lg:col-span-5 flex flex-col gap-2">
            {PREVIEW_ROWS.map((row, idx) => (
              <button
                key={row.role}
                type="button"
                onClick={() => setSelectedIdx(idx)}
                className={`text-left p-4 rounded-md border transition-colors ${
                  selectedIdx === idx
                    ? 'bg-surface-lowest border-primary ring-1 ring-primary'
                    : 'bg-surface-lowest border-outline-variant hover:bg-surface-low'
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h3 className="text-[14px] font-semibold text-on-surface m-0">{row.role}</h3>
                    <p className="text-[12px] text-on-surface-variant m-0 mt-0.5">{row.company}</p>
                  </div>
                  <span className="font-mono text-[13px] font-semibold text-primary tabular-nums">{row.score}</span>
                </div>
                <div className="flex items-center gap-2 mt-2.5">
                  <Badge tone={row.tone} dot>{row.eligibility}</Badge>
                  <Badge tone="neutral">{row.priority}</Badge>
                </div>
              </button>
            ))}
          </div>
          <Card className="lg:col-span-7 flex flex-col justify-between gap-4">
            <div className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-surface-variant pb-3">
                <div>
                  <h3 className="font-display text-[20px] font-bold text-on-surface m-0">{activeJob.role}</h3>
                  <p className="text-[13px] text-on-surface-variant m-0">{activeJob.company} · Demo preview</p>
                </div>
                <Badge tone={activeJob.tone} dot>{activeJob.eligibility}</Badge>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[13px]">
                <div className="bg-background border border-surface-variant rounded p-3">
                  <span className="font-mono text-[11px] uppercase text-on-surface-variant block">Suitability score</span>
                  <span className="font-mono text-[18px] font-semibold text-primary tabular-nums">{activeJob.score}</span>
                </div>
                <div className="bg-background border border-surface-variant rounded p-3">
                  <span className="font-mono text-[11px] uppercase text-on-surface-variant block">Recommended resume</span>
                  <span className="font-semibold text-on-surface">{activeJob.resume}</span>
                </div>
              </div>
              <p className="text-[13px] leading-[1.6] text-on-surface-variant m-0">{activeJob.note}</p>
            </div>
            <div className="pt-3 border-t border-surface-variant flex flex-wrap gap-2">
              <Link to="/register"><Button size="sm">Create Account to Start</Button></Link>
              <Link to="/login"><Button size="sm" variant="secondary">Sign In</Button></Link>
            </div>
          </Card>
        </div>
      </section>

      {/* Section 6: Why HireFlow */}
      <section id="why-hireflow" className="bg-surface-lowest border-y border-surface-variant">
        <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-14 grid grid-cols-1 lg:grid-cols-12 gap-8 items-start">
          <div className="lg:col-span-5">
            <p className="font-mono text-[12px] uppercase tracking-[0.05em] text-primary mb-1">Safety &amp; Transparency</p>
            <h2 className="font-display text-[26px] sm:text-[30px] font-bold tracking-[-0.02em] text-on-surface m-0">
              Automation With You in Control.
            </h2>
            <p className="text-[14px] leading-[1.6] text-on-surface-variant mt-2 mb-0">
              HireFlow refuses to fabricate candidate data, never bypasses CAPTCHAs or portal policies, and pauses on
              uncertain outcomes instead of retrying blindly.
            </p>
          </div>
          <div className="lg:col-span-7 grid grid-cols-1 sm:grid-cols-2 gap-3">
            {[
              ['Source of truth', 'Only explicitly confirmed resume edits update your verified candidate profile.'],
              ['Honest uncertainty', 'Missing salary, deadlines, and eligibility requirements stay explicitly unknown.'],
              ['Single-use approvals', 'Every submission uses a SHA-256 payload hash invalidated by any content edit.'],
              ['No hidden history', 'Temporary batch execution reports expire automatically without tracking hiring stages.'],
            ].map(([title, desc]) => (
              <div key={title} className="border border-outline-variant rounded-md p-4 bg-background">
                <h3 className="text-[14px] font-semibold text-on-surface m-0 mb-1 flex items-center gap-1.5">
                  <Icon name="verified" size={16} className="text-verified" />
                  {title}
                </h3>
                <p className="text-[13px] text-on-surface-variant m-0">{desc}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Section 7: Final CTA */}
      <section id="final-cta" className="max-w-[1280px] mx-auto w-full px-4 sm:px-6 py-14">
        <div className="bg-inverse-surface text-inverse-on-surface rounded-md p-8 sm:p-12 flex flex-col md:flex-row items-start md:items-center justify-between gap-6">
          <div className="max-w-xl">
            <h2 className="font-display text-[26px] sm:text-[32px] font-bold tracking-[-0.02em] m-0">
              Spend Less Time Applying. Focus More on Your Next Opportunity.
            </h2>
            <p className="text-[14px] text-inverse-on-surface/80 mt-2 mb-0">
              Set up your verified profile, upload your resumes, and let HireFlow handle structured evaluation and preparation.
            </p>
          </div>
          <div className="flex flex-wrap gap-2.5 shrink-0">
            <Link to="/register" className="px-5 py-2.5 rounded bg-surface-lowest text-on-surface text-[14px] font-semibold hover:bg-surface-low">
              Get Started Today
            </Link>
            <Link to="/login" className="px-5 py-2.5 rounded border border-inverse-on-surface/30 text-inverse-on-surface text-[14px] font-medium hover:bg-white/10">
              Login
            </Link>
          </div>
        </div>
      </section>

      <footer className="border-t border-outline-variant bg-surface-lowest mt-auto">
        <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-6 flex flex-wrap items-center justify-between gap-3 text-[12px] text-on-surface-variant">
          <span className="flex items-center gap-2 font-medium text-on-surface">
            <BrandMark size={20} />
            HireFlow
          </span>
          <span>Candidate-controlled job discovery, evaluation, preparation, and permitted submission.</span>
        </div>
      </footer>
    </div>
  );
}
