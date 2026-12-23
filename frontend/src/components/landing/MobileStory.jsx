import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Button, Icon } from '../UI';
import { SmartphoneFrame } from './DeviceFrames';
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

export default function MobileStory() {
  const [featureIdx, setFeatureIdx] = useState(0);
  const [stepIdx, setStepIdx] = useState(0);
  const [scoreIdx, setScoreIdx] = useState(0);
  const [safetyVisible, setSafetyVisible] = useState(false);

  const featTrackRef = useRef(null);
  const howTrackRef = useRef(null);
  const scoreTrackRef = useRef(null);
  const safetyRef = useRef(null);

  useEffect(() => {
    let raf = 0;
    const stepFromTrack = (el, count) => {
      if (!el) return null;
      const rect = el.getBoundingClientRect();
      const span = rect.height - window.innerHeight;
      if (span <= 0) return null;
      const p = Math.min(1, Math.max(0, -rect.top / span));
      return Math.min(count - 1, Math.floor(p * count));
    };

    const onScroll = () => {
      if (raf) return;
      raf = window.requestAnimationFrame(() => {
        raf = 0;
        const f = stepFromTrack(featTrackRef.current, STORY_MODULES.length);
        if (f !== null) setFeatureIdx(f);
        const h = stepFromTrack(howTrackRef.current, WORKFLOW_STEPS.length);
        if (h !== null) setStepIdx(h);
        const s = stepFromTrack(scoreTrackRef.current, SCORING_STANDARDS.length);
        if (s !== null) setScoreIdx(s);
      });
    };

    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    return () => {
      window.removeEventListener('scroll', onScroll);
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, []);

  useEffect(() => {
    const obs = new IntersectionObserver(
      (entries) => {
        entries.forEach((e) => {
          if (e.isIntersecting) setSafetyVisible(true);
        });
      },
      { threshold: 0.2 }
    );
    if (safetyRef.current) obs.observe(safetyRef.current);
    return () => obs.disconnect();
  }, []);

  const activeModule = STORY_MODULES[featureIdx];
  const activeStep = WORKFLOW_STEPS[stepIdx];
  const activeScore = SCORING_STANDARDS[scoreIdx];

  return (
    <div className="lg:hidden">
      {/* Mobile Hero */}
      <section className="px-4 pt-10 pb-14 bg-gradient-to-b from-surface-low/65 via-background to-background border-b border-surface-variant text-center space-y-6">
        <div className="space-y-4 max-w-md mx-auto">
          <span className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-surface-lowest border border-outline-variant text-[10.5px] font-mono font-semibold uppercase tracking-[0.06em] text-primary">
            <span className="w-1.5 h-1.5 rounded-full bg-primary" />
            Mobile Web Platform
          </span>
          <h1 className="font-display text-[34px] leading-[1.08] font-bold tracking-[-0.03em] text-on-surface m-0">
            Your Next Role. <span className="text-primary">Evaluated Fairly.</span> Approved by You.
          </h1>
          <p className="text-[14.5px] leading-[1.6] text-on-surface-variant m-0">
            Discover jobs from permitted sources, keep location out of scoring, and approve every payload before submission.
          </p>
          <div className="flex flex-col gap-2.5 pt-1">
            <Link to="/register" className="w-full">
              <Button size="lg" icon="arrow_forward" className="w-full rounded-full">
                Get Started Free
              </Button>
            </Link>
            <a
              href="#mobile-features"
              className="w-full inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-full border border-outline-variant bg-surface-lowest text-[14px] font-medium text-on-surface"
            >
              Explore Features
              <Icon name="arrow_downward" size={16} />
            </a>
          </div>
        </div>

        <SmartphoneFrame url="hireflow.app/overview" sectionPill="Overview">
          <HeroScreen mobile />
        </SmartphoneFrame>
      </section>

      {/* Mobile Features Walkthrough (scroll-only) */}
      <section id="mobile-features" ref={featTrackRef} className="relative h-[280vh] bg-background">
        <div className="sticky top-16 h-[calc(100vh-4rem)] px-4 py-6 flex flex-col justify-center gap-4">
          <div className="text-center space-y-1.5 max-w-sm mx-auto">
            <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
              Features • {activeModule.num} / 05
            </p>
            <h2 className="font-display text-[22px] leading-[1.15] font-bold text-on-surface m-0">
              {activeModule.short}
            </h2>
            <div className="w-32 h-1.5 mx-auto rounded-full bg-surface-container overflow-hidden">
              <div
                className="h-full rounded-full bg-primary transition-all duration-300"
                style={{ width: `${((featureIdx + 1) / STORY_MODULES.length) * 100}%` }}
              />
            </div>
          </div>

          <SmartphoneFrame url={activeModule.url} sectionPill={activeModule.short}>
            <FeatureModuleScreen module={activeModule} mobile />
          </SmartphoneFrame>
        </div>
      </section>

      {/* Mobile How It Works (scroll-only) */}
      <section
        id="mobile-how-it-works"
        ref={howTrackRef}
        className="relative h-[240vh] bg-surface-lowest border-y border-surface-variant"
      >
        <div className="sticky top-16 h-[calc(100vh-4rem)] px-4 py-6 flex flex-col justify-center gap-4">
          <div className="text-center space-y-1.5 max-w-sm mx-auto">
            <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
              How It Works • {activeStep.num} / 04
            </p>
            <h2 className="font-display text-[22px] leading-[1.15] font-bold text-on-surface m-0">
              {activeStep.title}
            </h2>
            <div className="w-32 h-1.5 mx-auto rounded-full bg-surface-container overflow-hidden">
              <div
                className="h-full rounded-full bg-primary transition-all duration-300"
                style={{ width: `${((stepIdx + 1) / WORKFLOW_STEPS.length) * 100}%` }}
              />
            </div>
          </div>

          <SmartphoneFrame url={activeStep.url} sectionPill={`Step ${activeStep.num}`}>
            <WorkflowScreen stepIdx={stepIdx} mobile />
          </SmartphoneFrame>
        </div>
      </section>

      {/* Mobile Evaluation Standard (scroll-only, non-clickable status pills) */}
      <section id="mobile-scoring" ref={scoreTrackRef} className="relative h-[240vh] bg-background">
        <div className="sticky top-16 h-[calc(100vh-4rem)] px-4 py-6 flex flex-col justify-center gap-4">
          <div className="text-center max-w-sm mx-auto space-y-2">
            <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
              Evaluation Standard • 0{scoreIdx + 1} / 0{SCORING_STANDARDS.length}
            </p>
            <h2 className="font-display text-[22px] leading-[1.12] font-bold text-on-surface m-0">
              {activeScore.title}
            </h2>
            <div className="grid grid-cols-2 gap-1.5 select-none">
              {SCORING_STANDARDS.map((s, idx) => (
                <span
                  key={s.key}
                  className={`px-2 py-1 rounded border text-[11px] font-semibold transition-colors duration-300 ${
                    idx === scoreIdx
                      ? 'bg-[#0B1C30] border-[#0B1C30] text-white'
                      : 'bg-surface-lowest border-outline-variant text-on-surface-variant'
                  }`}
                >
                  {s.title}
                </span>
              ))}
            </div>
          </div>

          <SmartphoneFrame url={`hireflow.app/eval/${activeScore.key}`} sectionPill="Evaluation">
            <ScoringScreen activeKey={activeScore.key} mobile />
          </SmartphoneFrame>
        </div>
      </section>

      {/* Mobile Safety (scroll fade reveal) */}
      <section
        id="mobile-safety"
        ref={safetyRef}
        className="px-4 py-14 bg-surface-lowest border-t border-surface-variant"
      >
        <div
          className={`space-y-6 transition-all duration-700 ease-out ${
            safetyVisible ? 'opacity-100 translate-y-0' : 'opacity-0 translate-y-8'
          }`}
        >
          <div className="text-center max-w-sm mx-auto space-y-2">
            <p className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.06em] text-primary m-0">
              Safety &amp; Transparency
            </p>
            <h2 className="font-display text-[26px] leading-[1.12] font-bold text-on-surface m-0">
              Automation With You in Control.
            </h2>
            <p className="text-[13.5px] text-on-surface-variant m-0">
              SHA-256 content-hash approvals, isolated browser worker execution, and zero permanent history tracking.
            </p>
          </div>

          <SmartphoneFrame url="hireflow.app/safety" sectionPill="Safety">
            <SafetyPreviewScreen mobile />
          </SmartphoneFrame>
        </div>
      </section>
    </div>
  );
}
