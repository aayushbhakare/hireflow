import React, { useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { AuthLayout } from './AuthPage';
import { Alert, Button, Icon, Input } from '../components/UI';
import { apiFetch, formatError } from '../lib/api';

export default function VerifyEmailPage() {
  const [params] = useSearchParams();
  const location = useLocation();
  const navigate = useNavigate();
  const fromRegister = Boolean(location.state?.fromRegister);

  const [email, setEmail] = useState(params.get('email') || '');
  const [otp, setOtp] = useState('');
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [cooldown, setCooldown] = useState(fromRegister ? 60 : 0);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState(location.state?.notice || '');

  useEffect(() => {
    if (cooldown <= 0) return undefined;
    const t = setTimeout(() => setCooldown((prev) => prev - 1), 1000);
    return () => clearTimeout(t);
  }, [cooldown]);

  async function handleVerify(e) {
    e.preventDefault();
    setError('');
    setSuccessMsg('');
    if (otp.length !== 6) {
      setError('Please enter the complete 6-digit verification code.');
      return;
    }
    setLoading(true);
    try {
      const res = await apiFetch('/api/auth/verify-email/', {
        method: 'POST',
        body: { email, otp },
      });
      if (!res.ok) {
        setError(formatError(res.data, 'Verification failed.'));
        return;
      }
      setSuccessMsg('Email verified successfully! Redirecting to sign in...');
      setTimeout(() => navigate(`/login?email=${encodeURIComponent(email)}`), 1200);
    } finally {
      setLoading(false);
    }
  }

  async function handleResend() {
    if (cooldown > 0 || !email) return;
    setResending(true);
    setError('');
    setSuccessMsg('');
    try {
      const res = await apiFetch('/api/auth/resend-verification/', {
        method: 'POST',
        body: { email },
      });
      if (!res.ok) {
        setError(formatError(res.data, 'Failed to resend verification code.'));
        return;
      }
      setSuccessMsg(res.data?.detail || 'If the account requires verification, a new 6-digit code has been sent.');
      setCooldown(60);
    } finally {
      setResending(false);
    }
  }

  return (
    <AuthLayout
      title="Verify your email"
      subtitle={`Enter the 6-digit code sent to ${email || 'your email address'}.`}
      footer={
        <div className="flex items-center justify-between gap-2">
          <Link to="/login" className="text-primary hover:underline font-medium">Back to Sign in</Link>
          <Link to="/register" className="text-on-surface-variant hover:text-on-surface">Create account</Link>
        </div>
      }
    >
      {error ? <Alert tone="error" className="mb-4">{error}</Alert> : null}
      {successMsg ? <Alert tone="success" className="mb-4">{successMsg}</Alert> : null}

      <form onSubmit={handleVerify} className="space-y-4">
        <Input
          label="Email Address"
          name="email"
          type="email"
          required
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          placeholder="you@example.com"
        />
        <Input
          label="6-Digit Verification Code"
          name="otp"
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          required
          value={otp}
          onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
          placeholder="000000"
          className="[&_input]:font-mono [&_input]:text-center [&_input]:tracking-[0.35em] [&_input]:text-[18px]"
        />
        <Button type="submit" loading={loading} disabled={otp.length !== 6} className="w-full" size="lg">
          Verify &amp; Proceed
        </Button>
      </form>

      <div className="mt-5 pt-4 border-t border-surface-variant flex items-center justify-between text-[13px] text-on-surface-variant">
        <span>Didn&apos;t receive the code?</span>
        <button
          type="button"
          onClick={handleResend}
          disabled={cooldown > 0 || resending || !email}
          className="inline-flex items-center gap-1 font-semibold text-primary hover:underline disabled:text-outline disabled:no-underline"
        >
          {resending ? <Icon name="progress_activity" size={14} className="animate-spin" /> : <Icon name="refresh" size={14} />}
          {cooldown > 0 ? `Resend in ${cooldown}s` : 'Resend Code'}
        </button>
      </div>
    </AuthLayout>
  );
}
