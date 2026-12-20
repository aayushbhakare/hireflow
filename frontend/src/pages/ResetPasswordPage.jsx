import React, { useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { AuthLayout } from './AuthPage';
import { Alert, Button, Input } from '../components/UI';
import { apiFetch, formatError } from '../lib/api';

export default function ResetPasswordPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();

  const [form, setForm] = useState({
    email: params.get('email') || '',
    otp: '',
    new_password: '',
    confirm_password: '',
  });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  function updateField(name, value) {
    setForm((prev) => ({ ...prev, [name]: value }));
    if (error) setError('');
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setError('');
    setSuccessMsg('');

    if (form.otp.length !== 6) {
      setError('Enter the 6-digit reset code.');
      return;
    }
    if (form.new_password.length < 8) {
      setError('Password must be at least 8 characters long.');
      return;
    }
    if (form.new_password !== form.confirm_password) {
      setError('Passwords do not match.');
      return;
    }

    setLoading(true);
    try {
      const res = await apiFetch('/api/auth/password-reset/confirm/', {
        method: 'POST',
        body: {
          email: form.email,
          otp: form.otp,
          new_password: form.new_password,
        },
      });
      if (!res.ok) {
        setError(formatError(res.data, 'Failed to reset password. Please check the code and try again.'));
        return;
      }
      setSuccessMsg('Your password has been reset successfully! Redirecting to sign in...');
      setTimeout(() => navigate(`/login?email=${encodeURIComponent(form.email)}`), 1500);
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthLayout
      title="Set new password"
      subtitle="Enter the 6-digit reset code and choose your new password."
      footer={
        <div className="flex items-center justify-between gap-2">
          <Link to="/forgot-password" className="text-on-surface-variant hover:text-on-surface">Request new code</Link>
          <Link to="/login" className="text-primary hover:underline font-medium">Back to Sign in</Link>
        </div>
      }
    >
      {error ? <Alert tone="error" className="mb-4">{error}</Alert> : null}
      {successMsg ? <Alert tone="success" className="mb-4">{successMsg}</Alert> : null}

      <form onSubmit={handleSubmit} className="space-y-4">
        <Input
          label="Email Address"
          name="email"
          type="email"
          required
          value={form.email}
          onChange={(e) => updateField('email', e.target.value)}
          placeholder="you@example.com"
        />
        <Input
          label="6-Digit Reset Code"
          name="otp"
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={6}
          required
          value={form.otp}
          onChange={(e) => updateField('otp', e.target.value.replace(/\D/g, '').slice(0, 6))}
          placeholder="000000"
          className="[&_input]:font-mono [&_input]:text-center [&_input]:tracking-[0.35em] [&_input]:text-[18px]"
        />
        <Input
          label="New Password"
          name="new_password"
          type="password"
          autoComplete="new-password"
          required
          value={form.new_password}
          onChange={(e) => updateField('new_password', e.target.value)}
          placeholder="Minimum 8 characters"
        />
        <Input
          label="Confirm New Password"
          name="confirm_password"
          type="password"
          autoComplete="new-password"
          required
          value={form.confirm_password}
          onChange={(e) => updateField('confirm_password', e.target.value)}
          placeholder="Repeat new password"
        />
        <Button type="submit" loading={loading} disabled={form.otp.length !== 6} className="w-full" size="lg">
          Save New Password
        </Button>
      </form>
    </AuthLayout>
  );
}
