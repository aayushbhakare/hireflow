import React from 'react';
import { BrandMark } from '../AppShell';
import { Icon } from '../UI';

const LAPTOP_TABS = ['Overview', 'Discovery', 'Evaluation', 'Resumes', 'Prep', 'Batches'];

export function LaptopFrame({
  url = 'hireflow.app/overview',
  activeTab = 'Overview',
  rightBadge = 'WEB APP',
  children,
  className = '',
}) {
  return (
    <div className={`w-full max-w-[640px] mx-auto select-none ${className}`}>
      {/* Screen lid */}
      <div className="relative rounded-t-[16px] rounded-b-[4px] bg-[#0B1C30] p-[9px] sm:p-[11px] shadow-[0_24px_56px_-18px_rgba(11,28,48,0.28)] ring-1 ring-white/10">
        {/* Camera dot */}
        <div className="absolute top-[4px] left-1/2 -translate-x-1/2 w-[5px] h-[5px] rounded-full bg-slate-600/70" />

        {/* Browser chrome */}
        <div className="rounded-[9px] bg-surface-lowest overflow-hidden flex flex-col aspect-[16/10]">
          {/* Address bar */}
          <div className="shrink-0 h-9 px-3 bg-surface-low/80 border-b border-surface-variant flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 shrink-0">
              <span className="w-2.5 h-2.5 rounded-full bg-[#FF5F57]" />
              <span className="w-2.5 h-2.5 rounded-full bg-[#FEBC2E]" />
              <span className="w-2.5 h-2.5 rounded-full bg-[#28C840]" />
            </div>
            <div className="flex-1 max-w-[280px] mx-auto px-2.5 py-0.5 rounded bg-surface-lowest border border-outline-variant/60 flex items-center justify-center gap-1.5 text-[10.5px] font-mono text-on-surface-variant truncate">
              <Icon name="lock" size={11} className="text-verified" />
              <span className="truncate">{url}</span>
            </div>
            <span className="shrink-0 px-1.5 py-0.5 rounded-sm bg-secondary-container/70 text-primary font-mono text-[9px] font-semibold tracking-wider">
              {rightBadge}
            </span>
          </div>

          {/* Inner app header */}
          <div className="shrink-0 h-9 px-3.5 bg-surface-lowest border-b border-surface-variant flex items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 shrink-0">
              <BrandMark size={16} />
              <span className="font-display text-[11px] font-bold tracking-[-0.02em] text-on-surface">
                HireFlow
              </span>
            </div>
            <div className="hidden sm:flex items-center gap-1 overflow-hidden">
              {LAPTOP_TABS.map((tab) => (
                <span
                  key={tab}
                  className={`px-2 py-0.5 rounded-sm text-[9.5px] font-medium whitespace-nowrap ${
                    tab === activeTab
                      ? 'bg-surface-low text-primary font-semibold'
                      : 'text-on-surface-variant'
                  }`}
                >
                  {tab}
                </span>
              ))}
            </div>
            <span className="shrink-0 px-2 py-0.5 rounded-sm bg-[#0B1C30] text-white text-[9px] font-mono font-medium">
              DEMO DATA
            </span>
          </div>

          {/* Inner screen content */}
          <div className="flex-1 min-h-0 overflow-hidden bg-background p-3 sm:p-4 flex flex-col">
            {children}
          </div>
        </div>
      </div>

      {/* Aluminum base */}
      <div className="relative h-[10px] sm:h-[12px] mx-[-2%] rounded-b-[10px] bg-gradient-to-b from-[#DDE4F0] via-[#C8D3E4] to-[#AEBCCF] shadow-[0_8px_18px_-6px_rgba(11,28,48,0.22)]">
        <div className="w-[16%] h-[4px] mx-auto rounded-b-[4px] bg-[#9FB0C7]" />
      </div>
    </div>
  );
}

export function SmartphoneFrame({
  url = 'hireflow.app',
  sectionPill = 'Overview',
  children,
  className = '',
}) {
  return (
    <div
      className={`relative w-full max-w-[292px] mx-auto rounded-[42px] bg-[#0B1C30] p-[9px] shadow-[0_24px_56px_-18px_rgba(11,28,48,0.34)] ring-1 ring-white/15 select-none ${className}`}
    >
      {/* Inner 9:19.5 display */}
      <div className="relative aspect-[9/19.5] w-full rounded-[33px] bg-surface-lowest overflow-hidden flex flex-col">
        {/* Status bar + Dynamic Island */}
        <div className="shrink-0 h-8 px-5 flex items-center justify-between text-[10px] font-semibold text-on-surface">
          <span className="font-mono">9:41</span>
          <span className="w-[74px] h-[20px] rounded-full bg-[#0B1C30]" />
          <div className="flex items-center gap-1">
            <Icon name="signal_cellular_alt" size={11} />
            <Icon name="wifi" size={11} />
            <Icon name="battery_full" size={11} />
          </div>
        </div>

        {/* Mini address bar */}
        <div className="shrink-0 px-3 pb-2 border-b border-surface-variant">
          <div className="h-6 px-2.5 rounded-full bg-surface-low border border-outline-variant/50 flex items-center justify-center gap-1 text-[9.5px] font-mono text-on-surface-variant truncate">
            <Icon name="lock" size={10} className="text-verified" />
            <span className="truncate">{url}</span>
          </div>
        </div>

        {/* Inner mobile app bar */}
        <div className="shrink-0 h-9 px-3 bg-surface-lowest border-b border-surface-variant flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 min-w-0">
            <BrandMark size={16} />
            <span className="font-display text-[11.5px] font-bold text-on-surface truncate">HireFlow</span>
          </div>
          <span className="shrink-0 px-2 py-0.5 rounded-full bg-surface-low border border-primary/20 text-primary text-[9.5px] font-semibold">
            {sectionPill}
          </span>
        </div>

        {/* Content body */}
        <div className="flex-1 min-h-0 overflow-hidden bg-background p-3 flex flex-col gap-2.5">
          {children}
        </div>

        {/* Home indicator */}
        <div className="shrink-0 h-5 bg-background flex items-center justify-center">
          <span className="w-24 h-1 rounded-full bg-on-surface/20" />
        </div>
      </div>
    </div>
  );
}
