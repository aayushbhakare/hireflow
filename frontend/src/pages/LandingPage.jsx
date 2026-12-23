import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { BrandMark } from '../components/AppShell';
import { Icon } from '../components/UI';
import DesktopStory from '../components/landing/DesktopStory';
import MobileStory from '../components/landing/MobileStory';

export default function LandingPage() {
  const [mobileMenu, setMobileMenu] = useState(false);
  const [ctaProgress, setCtaProgress] = useState(0);
  const ctaRef = useRef(null);

  useEffect(() => {
    let raf = 0;
    const onScroll = () => {
      if (raf) return;
      raf = window.requestAnimationFrame(() => {
        raf = 0;
        const el = ctaRef.current;
        if (!el) return;
        const rect = el.getBoundingClientRect();
        const vh = window.innerHeight || 900;
        // Smoothly fade & rise from 0 when entering bottom of viewport to 1 when comfortably visible
        const p = Math.min(1, Math.max(0, (vh - rect.top) / (vh * 0.65)));
        setCtaProgress(p);
      });
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
    return () => {
      window.removeEventListener('scroll', onScroll);
      if (raf) window.cancelAnimationFrame(raf);
    };
  }, []);

  return (
    <div className="min-h-screen bg-background text-on-surface flex flex-col">
      {/* Shared sticky header */}
      <header className="sticky top-0 z-40 h-16 bg-surface-lowest/95 backdrop-blur-sm border-b border-outline-variant">
        <div className="max-w-[1280px] mx-auto h-full px-4 sm:px-6 flex items-center justify-between gap-4">
          <Link to="/" className="flex items-center gap-2.5 shrink-0">
            <BrandMark size={28} />
            <span className="font-display text-[19px] font-bold tracking-[-0.02em] text-on-surface">
              HireFlow
            </span>
          </Link>

          <div className="hidden lg:flex items-center gap-3 shrink-0">
            <Link
              to="/login"
              className="px-3 py-2 text-[13px] font-medium text-on-surface hover:text-primary transition-colors"
            >
              Sign In
            </Link>
            <Link
              to="/register"
              className="inline-flex items-center gap-1.5 px-5 py-2 rounded-full bg-[#0B1C30] text-white text-[13px] font-semibold hover:bg-primary transition-colors"
            >
              Get Started
              <Icon name="arrow_forward" size={15} />
            </Link>
          </div>

          <button
            type="button"
            onClick={() => setMobileMenu((v) => !v)}
            aria-label="Toggle menu"
            className="lg:hidden w-9 h-9 rounded border border-outline-variant flex items-center justify-center text-on-surface"
          >
            <Icon name={mobileMenu ? 'close' : 'menu'} size={20} />
          </button>
        </div>

        {mobileMenu ? (
          <div className="lg:hidden bg-surface-lowest border-b border-outline-variant px-4 py-4 flex gap-2 shadow-overlay">
            <Link
              to="/login"
              className="flex-1 text-center px-3 py-2 rounded-full border border-outline-variant text-[13px] font-medium"
            >
              Sign In
            </Link>
            <Link
              to="/register"
              className="flex-1 text-center px-3 py-2 rounded-full bg-[#0B1C30] text-white text-[13px] font-semibold"
            >
              Get Started
            </Link>
          </div>
        ) : null}
      </header>

      {/* Device-specific scroll storytelling */}
      <main className="flex-1">
        <DesktopStory />
        <MobileStory />

        {/* Final full-bleed CTA band with scroll-driven fade & rise */}
        <section
          ref={ctaRef}
          className="relative overflow-hidden bg-[#0B1C30] text-white py-20 sm:py-28 px-4 sm:px-6 text-center"
        >
          <div
            className="pointer-events-none absolute inset-0 transition-opacity duration-200"
            style={{
              opacity: 0.25 + ctaProgress * 0.75,
              background:
                'radial-gradient(circle at 50% 45%, rgba(0, 55, 176, 0.42), rgba(11, 28, 48, 0) 64%)',
            }}
          />
          <div
            className="relative max-w-2xl mx-auto space-y-5 transition-all duration-300 ease-out"
            style={{
              opacity: ctaProgress,
              transform: `translateY(${Math.round((1 - ctaProgress) * 28)}px)`,
            }}
          >
            <span className="inline-flex items-center gap-2 px-3.5 py-1 rounded-full bg-white/10 border border-white/15 font-mono text-[11px] uppercase tracking-[0.06em] text-white/85">
              <Icon name="verified_user" size={14} />
              Verified • Location-Free • User-Approved
            </span>
            <h2 className="font-display text-[32px] sm:text-[44px] leading-[1.08] font-bold tracking-[-0.025em] m-0">
              Your Next Opportunity Starts With Precision.
            </h2>
            <p className="text-[15px] text-white/75 leading-[1.6] m-0 max-w-xl mx-auto">
              Build your verified profile, upload your resumes, and let HireFlow handle structured evaluation, preparation,
              and hash-bound application safety.
            </p>
            <div className="flex flex-wrap items-center justify-center gap-3 pt-2">
              <Link
                to="/register"
                className="inline-flex items-center gap-2 px-6 py-3 rounded-full bg-white text-[#0B1C30] text-[14px] font-semibold hover:bg-surface-low transition-colors"
              >
                Start Using HireFlow
                <Icon name="arrow_forward" size={16} />
              </Link>
              <Link
                to="/login"
                className="inline-flex items-center gap-2 px-6 py-3 rounded-full border border-white/25 text-white text-[14px] font-medium hover:bg-white/10 transition-colors"
              >
                Sign In
              </Link>
            </div>
          </div>
        </section>
      </main>

      {/* Clean multi-column footer */}
      <footer className="bg-surface-lowest border-t border-outline-variant">
        <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-12 grid grid-cols-1 md:grid-cols-12 gap-8">
          <div className="md:col-span-6 space-y-3">
            <Link to="/" className="inline-flex items-center gap-2.5">
              <BrandMark size={24} />
              <span className="font-display text-[17px] font-bold tracking-[-0.02em] text-on-surface">
                HireFlow
              </span>
            </Link>
            <p className="text-[13px] leading-[1.6] text-on-surface-variant m-0 max-w-sm">
              Candidate-controlled job discovery, explainable evaluation, grounded application preparation, and permitted
              submission safety.
            </p>
            <p className="text-[11.5px] font-mono text-outline m-0">
              Web application — accessible from desktop or mobile browser.
            </p>
          </div>

          <div className="md:col-span-3 space-y-2.5">
            <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-on-surface">
              Platform
            </div>
            <ul className="space-y-1.5 text-[13px] text-on-surface-variant list-none p-0 m-0">
              <li><a href="#features" className="hidden lg:inline hover:text-on-surface">Job Discovery</a><a href="#mobile-features" className="lg:hidden hover:text-on-surface">Job Discovery</a></li>
              <li><a href="#scoring" className="hidden lg:inline hover:text-on-surface">Evaluation Standard</a><a href="#mobile-scoring" className="lg:hidden hover:text-on-surface">Evaluation Standard</a></li>
              <li><a href="#how-it-works" className="hidden lg:inline hover:text-on-surface">How It Works</a><a href="#mobile-how-it-works" className="lg:hidden hover:text-on-surface">How It Works</a></li>
              <li><a href="#safety" className="hidden lg:inline hover:text-on-surface">Safety &amp; Approvals</a><a href="#mobile-safety" className="lg:hidden hover:text-on-surface">Safety &amp; Approvals</a></li>
            </ul>
          </div>

          <div className="md:col-span-3 space-y-2.5">
            <div className="font-mono text-[11px] font-semibold uppercase tracking-wider text-on-surface">
              Access
            </div>
            <ul className="space-y-1.5 text-[13px] text-on-surface-variant list-none p-0 m-0">
              <li><Link to="/register" className="hover:text-on-surface">Create Account</Link></li>
              <li><Link to="/login" className="hover:text-on-surface">Sign In</Link></li>
              <li><Link to="/forgot-password" className="hover:text-on-surface">Reset Password</Link></li>
            </ul>
          </div>
        </div>

        <div className="border-t border-surface-variant">
          <div className="max-w-[1280px] mx-auto px-4 sm:px-6 py-4 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-on-surface-variant">
            <span>© 2026 HireFlow.</span>
            <span className="font-mono">DEMO DATA shown inside previews • Illustrative examples only</span>
          </div>
        </div>
      </footer>
    </div>
  );
}
