import React, { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { BrandMark } from '../components/AppShell';
import { Alert, Button, Input } from '../components/UI';
import { apiFetch, formatError, safeNextUrl } from '../lib/api';
import { useAuth } from '../lib/auth';

export function AuthLayout({ title, subtitle, children, footer }) {
  return (
    <div className="min-h-screen bg-background flex flex-col justify-center px-4 py-10">
      <div className="w-full max-w-[440px] mx-auto">
        <Link to="/landing" className="inline-flex items-center gap-2.5 mb-6">
          <BrandMark size={30} />
          <span className="font-display text-[20px] font-bold tracking-[-0.02em] text-on-surface">HireFlow</span>
        </Link>
        <div className="bg-surface-lowest border border-outline-variant rounded-md p-6 sm:p-7">
          <h1 className="font-display text-[24px] leading-[30px] font-bold tracking-[-0.02em] text-on-surface m-0">
            {title}
          </h1>
          {subtitle ? <p className="text-[13px] text-on-surface-variant mt-1.5 mb-5">{subtitle}</p> : null}
          {children}
          {footer ? <div className="mt-5 pt-4 border-t border-surface-variant text-[13px] text-on-surface-variant">{footer}</div> : null}
        </div>
      </div>
    </div>
  );
}

export default function AuthPage({ defaultMode = 'login' }) {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const { setUser } = useAuth();
  const [mode, setMode] = useState(defaultMode);
  const [email, setEmail] = useState(params.get('email') || '');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [info, setInfo] = useState('');
  const [unverifiedEmail, setUnverifiedEmail] = useState('');

  useEffect(() => {
    setMode(defaultMode);
  }, [defaultMode]);

  const nextUrl = safeNextUrl(params.get('next'));

  async function handleSubmit(e) {
    e.preventDefault();
    setError('');
    setInfo('');
    setUnverifiedEmail('');

    if (mode === 'register') {
      if (password.length < 8) {
        setError('Password must be at least 8 characters long.');
        return;
      }
      if (password !== confirmPassword) {
        setError('Passwords do not match.');
        return;
      }
    }

    setLoading(true);
    try {
      const endpoint = mode === 'login' ? '/api/auth/login/' : '/api/auth/register/';
      const res = await apiFetch(endpoint, {
        method: 'POST',
        body: { email, password },
      });

      if (!res.ok) {
        if (mode === 'login' && res.status === 403) {
          setUnverifiedEmail(email.trim());
          setError(formatError(res.data, 'Please verify your email before signing in.'));
          return;
        }
        setError(formatError(res.data, mode === 'login' ? 'Invalid email or password.' : 'Registration failed.'));
        return;
      }

      if (mode === 'register') {
        const cleanEmail = email.trim();
        navigate(`/verify-email?email=${encodeURIComponent(cleanEmail)}`, {
          replace: true,
          state: {
            fromRegister: true,
            notice: res.data?.detail || `Account created. Enter the 6-digit code sent to ${cleanEmail}.`,
          },
        });
      } else {
        setUser(res.data?.user || (res.data?.email ? res.data : null));
        navigate(nextUrl, { replace: true });
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthLayout
      title={mode === 'login' ? 'Sign in to HireFlow' : 'Create your account'}
      subtitle={
        mode === 'login'
          ? 'Access your verified profile, resume library, and application workspace.'
          : 'Start with a verified account. We will send a 6-digit code to confirm your email.'
      }
      footer={
        mode === 'login' ? (
          <div className="text-center">
            Don&apos;t have an account?{' '}
            <button
              type="button"
              onClick={() => { setMode('register'); setError(''); setInfo(''); setUnverifiedEmail(''); navigate('/register', { replace: true }); }}
              className="text-primary hover:underline font-medium"
            >
              Create account
            </button>
          </div>
        ) : (
          <div className="text-center">
            Already have an account?{' '}
            <button
              type="button"
              onClick={() => { setMode('login'); setError(''); setInfo(''); setUnverifiedEmail(''); navigate('/login', { replace: true }); }}
              className="text-primary hover:underline font-medium"
            >
              Sign in
            </button>
          </div>
        )
      }
    >
      {/* Tab switcher matching Stitch Authentication screen */}
      <div className="grid grid-cols-2 p-1 rounded bg-surface-low border border-surface-variant mb-5" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'login'}
          onClick={() => { setMode('login'); setError(''); setInfo(''); setUnverifiedEmail(''); navigate('/login', { replace: true }); }}
          className={`py-1.5 rounded-sm text-[13px] font-semibold transition-colors ${
            mode === 'login' ? 'bg-surface-lowest text-primary border border-outline-variant' : 'text-on-surface-variant'
          }`}
        >
          Sign In
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'register'}
          onClick={() => { setMode('register'); setError(''); setInfo(''); setUnverifiedEmail(''); navigate('/register', { replace: true }); }}
          className={`py-1.5 rounded-sm text-[13px] font-semibold transition-colors ${
            mode === 'register' ? 'bg-surface-lowest text-primary border border-outline-variant' : 'text-on-surface-variant'
          }`}
        >
          Create Account
        </button>
      </div>

      {error ? (
        <Alert tone="error" className="mb-4">
          <span>{error}</span>
          {unverifiedEmail ? (
            <div className="mt-1.5">
              <Link
                to={`/verify-email?email=${encodeURIComponent(unverifiedEmail)}`}
                className="font-semibold underline hover:opacity-80"
              >
                Verify email with OTP →
              </Link>
            </div>
          ) : null}
        </Alert>
      ) : null}
      {info ? <Alert tone="success" className="mb-4">{info}</Alert> : null}

      <form onSubmit={handleSubmit} className="space-y-4">
        <Input
          label="Email Address"
          name="email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="you@example.com"
        />
        {mode === 'login' ? (
          <div className="flex flex-col gap-1.5">
            <div className="flex items-center justify-between gap-2">
              <label htmlFor="password" className="text-[13px] font-semibold text-on-surface">
                Password
              </label>
              <Link to="/forgot-password" className="text-[12px] font-medium text-primary hover:underline">
                Forgot password?
              </Link>
            </div>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Enter your password"
              className="w-full px-3 py-2 rounded bg-surface-lowest text-[14px] text-on-surface border border-outline-variant hover:border-outline/70 placeholder:text-outline transition-colors"
            />
          </div>
        ) : (
          <Input
            label="Password"
            name="password"
            type="password"
            autoComplete="new-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="Minimum 8 characters"
          />
        )}
        {mode === 'register' ? (
          <Input
            label="Confirm Password"
            name="confirm_password"
            type="password"
            autoComplete="new-password"
            required
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            placeholder="Repeat your password"
          />
        ) : null}

        <Button type="submit" loading={loading} className="w-full" size="lg">
          {mode === 'login' ? 'Sign In' : 'Create Account'}
        </Button>
      </form>
    </AuthLayout>
  );
}
