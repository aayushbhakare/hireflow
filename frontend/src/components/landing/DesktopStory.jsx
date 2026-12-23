import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Button, Icon } from '../UI';
import { LaptopFrame } from './DeviceFrames';
import {
  FeatureModuleScreen,
  HeroScreen,
  SafetyPreviewScreen,
  SCORING_STANDARDS,
  ScoringScreen,
  STORY_MODULES,
  WORKFLOW_STEPS,
  WorkflowScreen,
} from './HireFlowMockScreens';

export default function DesktopStory() {
  const [activeFeatureIdx, setActiveFeatureIdx] = useState(0);
  const [activeStepIdx, setActiveStepIdx] = useState(0);
  const [activeScoreIdx, setActiveScoreIdx] = useState(0);
  const [safetyVisible, setSafetyVisible] = useState(false);

  const featureTrackRef = useRef(null);
  const scoringTrackRef = useRef(null);
  const stepRefs = useRef([]);
  const safetyRef = useRef(null);

  // Scroll-driven tracks for Platform Walkthrough (01 -> 05) and Evaluation Standard (01 -> 04)
  useEffect(() => {
    let rafId = 0;
    const stepFromTrack = (el, count) => {
      if (!el) return null;
      const rect = el.getBoundingClientRect();
      const scrollable = rect.height - window.innerHeight;
      if (scrollable <= 0) return null;
      const progress = Math.min(1, Math.max(0, -rect.top / scrollable));
      return Math.min(count - 1, Math.floor(progress * count));
    };

    const onScroll = () => {
      if (rafId) return;
      rafId = window.requestAnimationFrame(() => {
        rafId = 0;
        const fIdx = stepFromTrack(featureTrackRef.current, STORY_MODULES.length);
        if (fIdx !== null) setActiveFeatureIdx(fIdx);
        const sIdx = stepFromTrack(scoringTrackRef.current, SCORING_STANDARDS.length);
        if (sIdx !== null) setActiveScoreIdx(sIdx);
      });
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    return () => {
      window.removeEventListener('scroll', onScroll);
      if (rafId) window.cancelAnimationFrame(rafId);
    };
  }, []);

  // Scroll-driven How It Works step cards + Safety reveal via IntersectionObserver
  useEffect(() => {
    const stepObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            const idx = Number(entry.target.getAttribute('data-step-idx'));
            if (!Number.isNaN(idx)) setActiveStepIdx(idx);
          }
        });
      },
      { rootMargin: '-38% 0px -42% 0px', threshold: 0 }
    );
    stepRefs.current.forEach((node) => {
      if (node) stepObserver.observe(node);
    });

    const safetyObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) setSafetyVisible(true);
        });
      },
      { threshold: 0.2 }
    );
    if (safetyRef.current) safetyObserver.observe(safetyRef.current);

    return () => {
      stepObserver.disconnect();
      safetyObserver.disconnect();
    };
  }, []);

  const activeModule = STORY_MODULES[activeFeatureIdx];
  const activeStep = WORKFLOW_STEPS[activeStepIdx];
  const activeScore = SCORING_STANDARDS[activeScoreIdx];

  return (
    <div className="hidden lg:block overflow-x-clip">
      {/* Band 1: Hero */}
      <section className="relative border-b border-surface-variant bg-gradient-to-b from-surface-low/60 via-background to-background">
        <div className="max-w-[1280px] mx-auto px-6 min-h-[calc(100vh-4rem)] py-14 grid grid-cols-12 gap-10 items-center">
          <div className="col-span-5 space-y-6">
            <span className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-surface-lowest border border-outline-variant text-[11px] font-mono font-semibold uppercase tracking-[0.06em] text-primary">
              <span className="w-1.5 h-1.5 rounded-full bg-primary" />
              Verified Web Platform
            </span>

            <h1 className="font-display text-[50px] xl:text-[56px] leading-[1.04] font-bold tracking-[-0.03em] text-on-surface m-0">
              Your Next Role.{' '}
              <span className="text-primary">Evaluated Fairly.</span> Applied Only With Approval.
            </h1>

            <p className="text-[16px] leading-[1.6] text-on-surface-variant m-0 max-w-lg">
              HireFlow discovers jobs across permitted sources, separates eligibility from suitability scoring, prepares
              grounded packages from your verified profile, and locks every submission to your approval.
            </p>

            <div className="flex items-center gap-3 pt-1">
              <Link to="/register">
                <Button size="lg" icon="arrow_forward" className="rounded-full px-6">
                  Get Started Free
                </Button>
              </Link>
              <a
                href="#features"
                className="inline-flex items-center gap-2 px-5 py-2.5 rounded-full border border-outline-variant bg-surface-lowest text-[14px] font-medium text-on-surface hover:bg-surface-low transition-colors"
              >
                Explore Features
                <Icon name="arrow_downward" size={16} />
              </a>
            </div>

            <div className="flex items-center gap-4 pt-1 text-[12px] text-on-surface-variant">
              <span className="inline-flex items-center gap-1.5">
                <Icon name="south" size={14} className="text-primary" />
                Scroll to explore inside the screen
              </span>
              <span className="text-outline-variant">|</span>
              <span>No hidden application history</span>
            </div>
          </div>

          <div className="col-span-7">
            <LaptopFrame url="hireflow.app/overview" activeTab="Overview">
              <HeroScreen />
            </LaptopFrame>
          </div>
        </div>
      </section>

      {/* Band 2: Pinned 5-module Platform Walkthrough (scroll-only) */}
      <section id="features" ref={featureTrackRef} className="relative h-[320vh] bg-background">
        <div className="sticky top-16 h-[calc(100vh-4rem)] flex flex-col justify-center">
          <div className="max-w-[1280px] mx-auto w-full px-6 space-y-6">
            <div className="flex items-center justify-between gap-6">
              <div className="flex items-center gap-2.5 text-[12px]">
                <span className="font-mono font-semibold uppercase tracking-[0.06em] text-primary">
                  Platform Walkthrough
                </span>
                <span className="text-outline-variant">•</span>
                <span className="text-on-surface-variant">Scroll to inspect all 5 modules inside the laptop</span>
              </div>
              <div className="flex items-center gap-3 shrink-0">
                <span className="font-mono text-[12px] font-semibold text-on-surface tabular-nums">
                  {activeModule.num} / 05
                </span>
                <div className="w-28 h-1.5 rounded-full bg-surface-container overflow-hidden">
                  <div
                    className="h-full rounded-full bg-primary transition-all duration-300"
                    style={{ width: `${((activeFeatureIdx + 1) / STORY_MODULES.length) * 100}%` }}
                  />
                </div>
              </div>
            </div>

            <div className="grid grid-cols-12 gap-10 items-center">
              <div className="col-span-5 space-y-5">
                {/* Non-clickable status pills */}
                <div className="flex flex-wrap gap-1.5 select-none">
                  {STORY_MODULES.map((m, idx) => (
                    <span
                      key={m.id}
                      className={`px-3 py-1 rounded-full text-[12px] font-medium border transition-colors duration-300 ${
                        idx === activeFeatureIdx
                          ? 'bg-[#0B1C30] border-[#0B1C30] text-white'
                          : 'bg-surface-lowest border-outline-variant text-on-surface-variant'
                      }`}
                    >
                      {m.num} {m.short}
                    </span>
                  ))}
                </div>

                <div key={activeModule.id} className="space-y-3 transition-all duration-300">
                  <p className="font-mono text-[11px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
                    {activeModule.eyebrow}
                  </p>
                  <h2 className="font-display text-[32px] xl:text-[36px] leading-[1.12] font-bold tracking-[-0.025em] text-on-surface m-0">
                    {activeModule.title}
                  </h2>
                  <p className="text-[14.5px] leading-[1.6] text-on-surface-variant m-0">
                    {activeModule.description}
                  </p>
                  <div className="flex flex-wrap gap-2 pt-1">
                    {activeModule.chips.map((chip) => (
                      <span
                        key={chip}
                        className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-surface-low border border-primary/20 text-[12px] font-medium text-primary"
                      >
                        <Icon name="check_circle" size={14} />
                        {chip}
                      </span>
                    ))}
                  </div>
                </div>
              </div>

              <div className="col-span-7">
                <LaptopFrame url={activeModule.url} activeTab={activeModule.tab}>
                  <FeatureModuleScreen module={activeModule} />
                </LaptopFrame>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Band 3: Alternating How It Works (Left Sticky Laptop, Right non-clickable scroll cards) */}
      <section id="how-it-works" className="bg-surface-lowest border-y border-surface-variant py-24">
        <div className="max-w-[1280px] mx-auto px-6">
          <div className="max-w-2xl mb-14">
            <p className="font-mono text-[11px] font-semibold uppercase tracking-[0.06em] text-primary mb-1.5">
              How It Works
            </p>
            <h2 className="font-display text-[34px] leading-[1.1] font-bold tracking-[-0.025em] text-on-surface m-0">
              From Verified Profile to Controlled Submission in Four Steps.
            </h2>
          </div>

          <div className="grid grid-cols-12 gap-10 items-start">
            <div className="col-span-7 sticky top-24">
              <LaptopFrame url={activeStep.url} activeTab={activeStep.tab}>
                <WorkflowScreen stepIdx={activeStepIdx} />
              </LaptopFrame>
            </div>

            <div className="col-span-5 space-y-6 select-none">
              {WORKFLOW_STEPS.map((step, idx) => {
                const active = idx === activeStepIdx;
                return (
                  <div
                    key={step.num}
                    data-step-idx={idx}
                    ref={(el) => {
                      stepRefs.current[idx] = el;
                    }}
                    className={`w-full rounded-md border p-6 transition-all duration-300 min-h-[190px] flex flex-col justify-between ${
                      active
                        ? 'bg-surface-lowest border-primary shadow-overlay translate-y-0 opacity-100'
                        : 'bg-background/60 border-outline-variant/60 opacity-55'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`px-2.5 py-0.5 rounded-full font-mono text-[11px] font-semibold ${
                          active ? 'bg-[#0B1C30] text-white' : 'bg-surface-container text-on-surface-variant'
                        }`}
                      >
                        Step {step.num}
                      </span>
                      <span className="font-mono text-[10.5px] font-semibold tracking-wider text-primary">
                        {step.tag}
                      </span>
                    </div>
                    <div className="my-3">
                      <h3 className="font-display text-[20px] font-bold text-on-surface m-0 mb-1.5">
                        {step.title}
                      </h3>
                      <p className="text-[13.5px] leading-[1.6] text-on-surface-variant m-0">{step.body}</p>
                    </div>
                    <div className="font-mono text-[11px] text-primary">{step.meta}</div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </section>

      {/* Band 4: Pinned Evaluation Standard Showcase (scroll-only) */}
      <section id="scoring" ref={scoringTrackRef} className="relative h-[260vh] bg-background">
        <div className="sticky top-16 h-[calc(100vh-4rem)] flex flex-col justify-center">
          <div className="max-w-[1280px] mx-auto w-full px-6 space-y-8">
            <div className="grid grid-cols-12 gap-8 items-end">
              <div className="col-span-7">
                <div className="flex items-center gap-3 mb-1.5">
                  <p className="font-mono text-[11px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
                    Evaluation Standard
                  </p>
                  <span className="font-mono text-[11px] font-semibold text-on-surface-variant tabular-nums">
                    0{activeScoreIdx + 1} / 0{SCORING_STANDARDS.length}
                  </span>
                </div>
                <h2 className="font-display text-[36px] leading-[1.08] font-bold tracking-[-0.025em] text-on-surface m-0">
                  Score Roles on <span className="text-primary">Real Fit</span>, Not Location or Keyword Stuffing.
                </h2>
              </div>
              <div className="col-span-5 flex flex-col items-end gap-2">
                <p className="text-[12.5px] leading-[1.5] text-on-surface-variant text-right m-0">
                  Scroll to compare all 4 evaluation outcomes — location never alters suitability or priority.
                </p>
                <div className="w-32 h-1.5 rounded-full bg-surface-container overflow-hidden">
                  <div
                    className="h-full rounded-full bg-primary transition-all duration-300"
                    style={{ width: `${((activeScoreIdx + 1) / SCORING_STANDARDS.length) * 100}%` }}
                  />
                </div>
              </div>
            </div>

            <div className="grid grid-cols-12 gap-10 items-center">
              {/* Non-clickable scroll-driven indicator cards */}
              <div className="col-span-5 space-y-2.5 select-none">
                {SCORING_STANDARDS.map((item, idx) => {
                  const active = idx === activeScoreIdx;
                  return (
                    <div
                      key={item.key}
                      className={`w-full rounded-md border px-4 py-3.5 transition-all duration-300 flex items-center justify-between gap-3 ${
                        active
                          ? 'bg-[#0B1C30] border-[#0B1C30] text-white shadow-overlay'
                          : 'bg-surface-lowest border-outline-variant text-on-surface opacity-65'
                      }`}
                    >
                      <div>
                        <div className="font-display text-[15px] font-bold">{item.title}</div>
                        <div className={`text-[11.5px] mt-0.5 ${active ? 'text-white/75' : 'text-on-surface-variant'}`}>
                          {item.score}
                        </div>
                      </div>
                      <span
                        className={`px-2 py-0.5 rounded-sm font-mono text-[9.5px] font-semibold shrink-0 ${
                          active ? 'bg-white/15 text-white' : 'bg-surface-low text-primary'
                        }`}
                      >
                        {item.badge}
                      </span>
                    </div>
                  );
                })}
              </div>

              <div className="col-span-7">
                <LaptopFrame url={`hireflow.app/evaluation/${activeScore.key}`} activeTab="Evaluation">
                  <ScoringScreen activeKey={activeScore.key} />
                </LaptopFrame>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* Band 5: Hash-Bound Safety Showcase (scroll fade & rise reveal) */}
      <section
        id="safety"
        ref={safetyRef}
        className="bg-surface-lowest border-t border-surface-variant py-24"
      >
        <div
          className={`max-w-[1280px] mx-auto px-6 grid grid-cols-12 gap-12 items-center transition-all duration-700 ease-out ${
            safetyVisible ? 'opacity-100 translate-y-0' : 'opacity-0 translate-y-8'
          }`}
        >
          <div className="col-span-7">
            <LaptopFrame url="hireflow.app/execution/safety" activeTab="Batches">
              <SafetyPreviewScreen />
            </LaptopFrame>
          </div>
          <div className="col-span-5 space-y-5">
            <p className="font-mono text-[11px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
              Safety &amp; Transparency
            </p>
            <h2 className="font-display text-[34px] leading-[1.1] font-bold tracking-[-0.025em] text-on-surface m-0">
              Automation With You Firmly in Control.
            </h2>
            <p className="text-[14.5px] leading-[1.6] text-on-surface-variant m-0">
              Every submission is bound to an exact SHA-256 content hash, isolated inside a dedicated browser worker, and
              halted cleanly whenever an outcome is uncertain.
            </p>
            <ul className="space-y-2.5 text-[13.5px] text-on-surface list-none p-0 m-0">
              {[
                'No fabricated skills, salaries, or experience dates',
                'Individual approval required for sensitive declarations',
                'Uncertain submissions pause instead of retrying blindly',
                'No persistent application history or hiring-stage tracking',
              ].map((line, i) => (
                <li
                  key={line}
                  className="flex items-start gap-2 transition-all duration-500 ease-out"
                  style={{
                    opacity: safetyVisible ? 1 : 0,
                    transform: safetyVisible ? 'translateY(0)' : 'translateY(10px)',
                    transitionDelay: `${180 + i * 90}ms`,
                  }}
                >
                  <Icon name="verified" size={17} className="text-verified mt-0.5" />
                  <span>{line}</span>
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>
    </div>
  );
}
