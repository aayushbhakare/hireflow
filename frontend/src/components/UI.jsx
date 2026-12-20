import React, { useEffect } from 'react';

export function Icon({ name, size = 18, filled = false, className = '' }) {
  return (
    <span
      className={`material-symbols-outlined select-none shrink-0 ${filled ? 'is-filled' : ''} ${className}`}
      style={{ fontSize: `${size}px` }}
      aria-hidden="true"
    >
      {name}
    </span>
  );
}

export function Button({
  variant = 'primary',
  size = 'md',
  type = 'button',
  icon = '',
  className = '',
  disabled = false,
  loading = false,
  children,
  ...rest
}) {
  const base =
    'inline-flex items-center justify-center gap-2 rounded font-medium transition-colors duration-state-change disabled:opacity-50 disabled:cursor-not-allowed whitespace-nowrap';
  const sizes = {
    sm: 'px-3 py-1.5 text-[13px] leading-[18px]',
    md: 'px-4 py-2 text-[13px] leading-[18px]',
    lg: 'px-5 py-2.5 text-[14px] leading-[20px]',
  };
  const variants = {
    primary: 'bg-primary text-on-primary border border-primary hover:bg-primary-container',
    secondary: 'bg-surface-lowest text-on-surface border border-outline-variant hover:bg-surface-low',
    ghost: 'bg-transparent text-on-surface-variant border border-transparent hover:bg-surface-low hover:text-on-surface',
    danger: 'bg-error text-on-error border border-error hover:opacity-90',
    'danger-soft': 'bg-error-container text-on-error-container border border-error/20 hover:bg-error hover:text-on-error',
    verified: 'bg-verified text-on-verified border border-verified hover:opacity-90',
  };
  return (
    <button
      type={type}
      disabled={disabled || loading}
      className={`${base} ${sizes[size] || sizes.md} ${variants[variant] || variants.primary} ${className}`}
      {...rest}
    >
      {loading ? <Icon name="progress_activity" size={16} className="animate-spin" /> : icon ? <Icon name={icon} size={16} /> : null}
      {children}
    </button>
  );
}

export function Badge({ tone = 'neutral', mono = false, dot = false, children, className = '' }) {
  const tones = {
    neutral: 'bg-surface-container text-on-surface-variant border-outline-variant/60',
    primary: 'bg-secondary-container text-primary border-primary/20',
    verified: 'bg-verified-container text-on-verified-container border-verified/20',
    warning: 'bg-warning-container text-on-warning-container border-warning/20',
    error: 'bg-error-container text-on-error-container border-error/20',
  };
  return (
    <span
      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-sm border text-[12px] leading-[16px] font-medium ${
        mono ? 'font-mono tabular-nums' : 'font-label'
      } ${tones[tone] || tones.neutral} ${className}`}
    >
      {dot ? <span className="w-1.5 h-1.5 rounded-full bg-current shrink-0" aria-hidden="true" /> : null}
      {children}
    </span>
  );
}

export function Card({ children, className = '', padding = 'p-5' }) {
  return (
    <section className={`bg-surface-lowest border border-outline-variant rounded-md ${padding} ${className}`}>
      {children}
    </section>
  );
}

export function StatCard({ label, value, hint, tone = 'default', icon }) {
  const valueTone = {
    default: 'text-on-surface',
    primary: 'text-primary',
    verified: 'text-verified',
    warning: 'text-warning',
    error: 'text-error',
  };
  return (
    <div className="bg-surface-lowest border border-outline-variant rounded-md p-4 flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12px] font-semibold uppercase tracking-[0.04em] font-mono text-on-surface-variant">
          {label}
        </span>
        {icon ? <Icon name={icon} size={16} className="text-on-surface-variant" /> : null}
      </div>
      <div className={`font-display text-[26px] leading-[32px] font-bold tabular-nums ${valueTone[tone] || valueTone.default}`}>
        {value}
      </div>
      {hint ? <p className="text-[12px] text-on-surface-variant m-0">{hint}</p> : null}
    </div>
  );
}

export function PageHeader({ eyebrow, title, description, actions }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-4 pb-5 border-b border-surface-variant">
      <div className="min-w-0">
        {eyebrow ? (
          <p className="font-mono text-[12px] font-medium uppercase tracking-[0.05em] text-primary mb-1">
            {eyebrow}
          </p>
        ) : null}
        <h1 className="font-display text-[26px] leading-[32px] font-bold tracking-[-0.02em] text-on-surface m-0">
          {title}
        </h1>
        {description ? <p className="text-[14px] text-on-surface-variant mt-1 mb-0 max-w-2xl">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2 shrink-0">{actions}</div> : null}
    </div>
  );
}

export function Alert({ tone = 'info', title, children, onDismiss, className = '' }) {
  const styles = {
    info: 'bg-surface-low border-primary/25 text-on-surface',
    success: 'bg-verified-container border-verified/30 text-on-verified-container',
    warning: 'bg-warning-container border-warning/30 text-on-warning-container',
    error: 'bg-error-container border-error/30 text-on-error-container',
  };
  const icons = {
    info: 'info',
    success: 'check_circle',
    warning: 'warning',
    error: 'error',
  };
  return (
    <div
      role={tone === 'error' ? 'alert' : 'status'}
      className={`flex items-start gap-2.5 px-3.5 py-2.5 rounded border text-[13px] leading-[19px] ${styles[tone] || styles.info} ${className}`}
    >
      <Icon name={icons[tone] || 'info'} size={18} className="mt-0.5" />
      <div className="flex-1 min-w-0">
        {title ? <p className="font-semibold m-0">{title}</p> : null}
        <div>{children}</div>
      </div>
      {onDismiss ? (
        <button type="button" onClick={onDismiss} aria-label="Dismiss message" className="opacity-70 hover:opacity-100">
          <Icon name="close" size={16} />
        </button>
      ) : null}
    </div>
  );
}

export function Input({ label, hint, error, id, className = '', ...rest }) {
  const inputId = id || rest.name;
  return (
    <label className={`flex flex-col gap-1.5 ${className}`} htmlFor={inputId}>
      {label ? <span className="text-[13px] font-semibold text-on-surface">{label}</span> : null}
      <input
        id={inputId}
        aria-invalid={error ? 'true' : undefined}
        className={`w-full px-3 py-2 rounded bg-surface-lowest text-[14px] text-on-surface border placeholder:text-outline transition-colors ${
          error ? 'border-error' : 'border-outline-variant hover:border-outline/70'
        }`}
        {...rest}
      />
      {error ? (
        <span className="text-[12px] text-error">{error}</span>
      ) : hint ? (
        <span className="text-[12px] text-on-surface-variant">{hint}</span>
      ) : null}
    </label>
  );
}

export function Textarea({ label, hint, error, id, rows = 4, className = '', ...rest }) {
  const inputId = id || rest.name;
  return (
    <label className={`flex flex-col gap-1.5 ${className}`} htmlFor={inputId}>
      {label ? <span className="text-[13px] font-semibold text-on-surface">{label}</span> : null}
      <textarea
        id={inputId}
        rows={rows}
        aria-invalid={error ? 'true' : undefined}
        className={`w-full px-3 py-2 rounded bg-surface-lowest text-[14px] text-on-surface border placeholder:text-outline transition-colors ${
          error ? 'border-error' : 'border-outline-variant hover:border-outline/70'
        }`}
        {...rest}
      />
      {error ? (
        <span className="text-[12px] text-error">{error}</span>
      ) : hint ? (
        <span className="text-[12px] text-on-surface-variant">{hint}</span>
      ) : null}
    </label>
  );
}

export function Select({ label, hint, options = [], id, className = '', children, ...rest }) {
  const inputId = id || rest.name;
  return (
    <label className={`flex flex-col gap-1.5 ${className}`} htmlFor={inputId}>
      {label ? <span className="text-[13px] font-semibold text-on-surface">{label}</span> : null}
      <select
        id={inputId}
        className="w-full px-3 py-2 rounded bg-surface-lowest text-[14px] text-on-surface border border-outline-variant hover:border-outline/70 transition-colors"
        {...rest}
      >
        {children || options.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
      {hint ? <span className="text-[12px] text-on-surface-variant">{hint}</span> : null}
    </label>
  );
}

export function EmptyState({ icon = 'inbox', title, description, action }) {
  return (
    <div className="bg-surface-lowest border border-dashed border-outline-variant rounded-md px-6 py-10 text-center flex flex-col items-center gap-3">
      <div className="w-11 h-11 rounded bg-surface-low text-primary flex items-center justify-center">
        <Icon name={icon} size={22} />
      </div>
      <div className="max-w-md">
        <h3 className="font-display text-[17px] font-semibold text-on-surface m-0">{title}</h3>
        {description ? <p className="text-[13px] text-on-surface-variant mt-1 mb-0">{description}</p> : null}
      </div>
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}

export function Skeleton({ rows = 3 }) {
  return (
    <div className="space-y-3" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="bg-surface-lowest border border-outline-variant rounded-md p-4 space-y-2">
          <div className="h-4 w-1/3 bg-surface-container rounded-sm animate-pulse" />
          <div className="h-3.5 w-2/3 bg-surface-low rounded-sm animate-pulse" />
        </div>
      ))}
    </div>
  );
}

export function Modal({ open, title, onClose, children, footer, maxWidth = 'max-w-2xl' }) {
  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div
      className="fixed inset-0 z-50 bg-on-surface/40 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
    >
      <div className={`w-full ${maxWidth} max-h-[90vh] bg-surface-lowest border border-outline-variant rounded-md shadow-overlay flex flex-col`}>
        <div className="flex items-center justify-between gap-3 px-5 py-3.5 border-b border-surface-variant">
          <h2 className="font-display text-[18px] font-semibold text-on-surface m-0 truncate">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close dialog"
            className="w-8 h-8 rounded flex items-center justify-center text-on-surface-variant hover:bg-surface-low hover:text-on-surface"
          >
            <Icon name="close" size={18} />
          </button>
        </div>
        <div className="p-5 overflow-y-auto flex-1">{children}</div>
        {footer ? <div className="px-5 py-3 border-t border-surface-variant flex flex-wrap justify-end gap-2">{footer}</div> : null}
      </div>
    </div>
  );
}
