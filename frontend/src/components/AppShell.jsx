import React, { useState } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import { useAuth } from '../lib/auth';
import { Icon } from './UI';

export const NAV_ITEMS = [
  { to: '/', label: 'Overview', icon: 'dashboard', end: true },
  { to: '/jobs/discover', label: 'Job Discovery', icon: 'travel_explore' },
  { to: '/jobs/batches', label: 'Batch Automation', icon: 'bolt' },
  { to: '/resumes', label: 'Resumes & Intel', icon: 'folder_open' },
  { to: '/jobs/analyze', label: 'JD Analysis', icon: 'fact_check' },
  { to: '/profile', label: 'Candidate Profile', icon: 'person' },
  { to: '/preferences', label: 'Job Preferences', icon: 'tune' },
  { to: '/portals', label: 'Portal Connections', icon: 'hub' },
  { to: '/ai', label: 'AI Settings', icon: 'smart_toy' },
];

export function BrandMark({ size = 28 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" fill="none" aria-hidden="true" className="shrink-0">
      <rect width="32" height="32" rx="6" fill="#0037B0" />
      <path d="M8 9h6v6H8V9zm10 0h6v6h-6V9zM8 18h16v5H8v-5z" fill="#FFFFFF" />
    </svg>
  );
}

export default function AppShell({ children }) {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);

  const initials = (user?.email || 'HF').slice(0, 2).toUpperCase();

  async function handleLogout() {
    // Navigate to the public landing page before clearing user state so
    // ProtectedRoute never flashes /login during sign-out.
    navigate('/landing', { replace: true });
    await logout();
    navigate('/', { replace: true });
  }

  return (
    <div className="min-h-screen flex bg-background text-on-surface">
      {/* Desktop persistent left rail (Alabaster & Cobalt) */}
      <aside
        className={`hidden lg:flex flex-col justify-between shrink-0 bg-surface-lowest border-r border-outline-variant transition-all duration-surface-enter ${
          collapsed ? 'w-[68px]' : 'w-[244px]'
        }`}
        aria-label="Workspace navigation"
      >
        <div className="flex flex-col">
          <div className="h-16 px-4 border-b border-surface-variant flex items-center justify-between gap-2">
            <Link to="/" className="flex items-center gap-2.5 min-w-0">
              <BrandMark size={28} />
              {!collapsed ? (
                <span className="font-display text-[18px] font-bold tracking-[-0.02em] text-on-surface truncate">
                  HireFlow
                </span>
              ) : null}
            </Link>
            <button
              type="button"
              onClick={() => setCollapsed((v) => !v)}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              className="w-7 h-7 rounded flex items-center justify-center text-on-surface-variant hover:bg-surface-low hover:text-on-surface"
            >
              <Icon name={collapsed ? 'chevron_right' : 'chevron_left'} size={18} />
            </button>
          </div>

          <nav className="p-2.5 flex flex-col gap-1" aria-label="Primary">
            {NAV_ITEMS.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                title={collapsed ? item.label : undefined}
                className={({ isActive }) =>
                  `flex items-center gap-2.5 px-2.5 py-2 rounded text-[13px] font-medium transition-colors duration-state-change ${
                    isActive
                      ? 'bg-secondary-container text-primary font-semibold'
                      : 'text-on-surface-variant hover:bg-surface-low hover:text-on-surface'
                  } ${collapsed ? 'justify-center' : ''}`
                }
              >
                {({ isActive }) => (
                  <>
                    <Icon name={item.icon} size={18} filled={isActive} />
                    {!collapsed ? <span className="truncate">{item.label}</span> : null}
                  </>
                )}
              </NavLink>
            ))}
          </nav>
        </div>

        <div className="p-3 border-t border-surface-variant">
          <div className={`flex items-center gap-2.5 ${collapsed ? 'justify-center' : ''}`}>
            <div className="w-8 h-8 rounded bg-primary text-on-primary flex items-center justify-center font-mono text-[12px] font-semibold shrink-0">
              {initials}
            </div>
            {!collapsed ? (
              <div className="min-w-0 flex-1">
                <p className="text-[12px] font-semibold text-on-surface truncate m-0">{user?.email}</p>
                <button
                  type="button"
                  onClick={handleLogout}
                  className="text-[12px] text-on-surface-variant hover:text-error p-0"
                >
                  Sign out
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </aside>

      {/* Mobile slide-over drawer */}
      {mobileOpen ? (
        <div
          className="fixed inset-0 z-50 lg:hidden bg-on-surface/40 flex"
          role="dialog"
          aria-modal="true"
          aria-label="Mobile navigation"
          onClick={(e) => {
            if (e.target === e.currentTarget) setMobileOpen(false);
          }}
        >
          <div className="w-[272px] max-w-[85vw] bg-surface-lowest border-r border-outline-variant h-full flex flex-col justify-between">
            <div>
              <div className="h-16 px-4 border-b border-surface-variant flex items-center justify-between">
                <Link to="/" onClick={() => setMobileOpen(false)} className="flex items-center gap-2.5">
                  <BrandMark size={26} />
                  <span className="font-display text-[17px] font-bold text-on-surface">HireFlow</span>
                </Link>
                <button
                  type="button"
                  onClick={() => setMobileOpen(false)}
                  aria-label="Close navigation"
                  className="w-8 h-8 rounded flex items-center justify-center text-on-surface-variant hover:bg-surface-low"
                >
                  <Icon name="close" size={20} />
                </button>
              </div>
              <nav className="p-3 flex flex-col gap-1" aria-label="Mobile primary">
                {NAV_ITEMS.map((item) => (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.end}
                    onClick={() => setMobileOpen(false)}
                    className={({ isActive }) =>
                      `flex items-center gap-2.5 px-3 py-2.5 rounded text-[14px] font-medium ${
                        isActive
                          ? 'bg-secondary-container text-primary font-semibold'
                          : 'text-on-surface-variant hover:bg-surface-low hover:text-on-surface'
                      }`
                    }
                  >
                    <Icon name={item.icon} size={18} />
                    <span>{item.label}</span>
                  </NavLink>
                ))}
              </nav>
            </div>
            <div className="p-4 border-t border-surface-variant flex flex-col gap-2">
              <p className="text-[12px] text-on-surface-variant truncate m-0">{user?.email}</p>
              <button
                type="button"
                onClick={() => {
                  setMobileOpen(false);
                  handleLogout();
                }}
                className="inline-flex items-center justify-center gap-2 px-3 py-2 rounded border border-outline-variant text-[13px] font-medium text-on-surface hover:bg-surface-low"
              >
                <Icon name="logout" size={16} />
                <span>Sign out</span>
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {/* Main Column */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="sticky top-0 z-30 h-14 lg:h-16 bg-surface-lowest border-b border-outline-variant px-4 lg:px-6 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation menu"
              className="lg:hidden w-9 h-9 rounded border border-outline-variant flex items-center justify-center text-on-surface hover:bg-surface-low"
            >
              <Icon name="menu" size={20} />
            </button>
            <Link to="/" className="lg:hidden flex items-center gap-2">
              <BrandMark size={24} />
              <span className="font-display text-[16px] font-bold text-on-surface">HireFlow</span>
            </Link>
            <span className="hidden lg:inline-flex items-center gap-1.5 font-mono text-[12px] text-on-surface-variant">
              <span className="w-2 h-2 rounded-full bg-verified" aria-hidden="true" />
              Verified Candidate Workspace
            </span>
          </div>

          <div className="flex items-center gap-2">
            <Link
              to="/jobs/discover"
              className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-outline-variant text-[13px] font-medium text-on-surface hover:bg-surface-low"
            >
              <Icon name="search" size={16} />
              <span>Discover Jobs</span>
            </Link>
            <button
              type="button"
              onClick={handleLogout}
              className="hidden sm:inline-flex items-center gap-1.5 px-3 py-1.5 rounded border border-outline-variant text-[13px] font-medium text-on-surface-variant hover:bg-surface-low hover:text-on-surface"
            >
              <Icon name="logout" size={16} />
              <span>Sign Out</span>
            </button>
          </div>
        </header>

        <main className="flex-1 w-full max-w-[1280px] mx-auto px-4 sm:px-6 py-6 min-w-0">
          {children}
        </main>
      </div>
    </div>
  );
}
