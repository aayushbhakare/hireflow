import React, { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { AuthLayout } from './AuthPage';
import { Alert, Button, Icon, Input } from '../components/UI';
import { apiFetch, formatError } from '../lib/api';

export default function ForgotPasswordPage() {
  const navigate = useNavigate();
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState('');

  async function handleSubmit(e) {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const res = await apiFetch('/api/auth/password-reset/request/', {
        method: 'POST',
        body: { email },
      });
      if (!res.ok) {
        setError(formatError(res.data, 'Unable to process request right now.'));
        return;
      }
      setSubmitted(true);
    } finally {
      setLoading(false);
    }
  }

  return (
    <AuthLayout
      title="Reset your password"
      subtitle="Enter your email address and we will send you a 6-digit password reset code."
      footer={
        <div className="text-center">
          <Link to="/login" className="text-primary hover:underline font-medium">Back to Sign in</Link>
        </div>
      }
    >
      {error ? <Alert tone="error" className="mb-4">{error}</Alert> : null}

      {submitted ? (
        <div className="space-y-4 text-center py-2">
          <div className="w-11 h-11 rounded bg-verified-container text-verified mx-auto flex items-center justify-center">
            <Icon name="check_circle" size={24} />
          </div>
          <h2 className="font-display text-[18px] font-semibold text-on-surface m-0">Request Processed</h2>
          <p className="text-[13px] text-on-surface-variant m-0">
            If an account with <strong className="text-on-surface">{email}</strong> exists, a 6-digit reset code has been dispatched.
          </p>
          <Button
            className="w-full"
            size="lg"
            icon="arrow_forward"
            onClick={() => navigate(`/reset-password?email=${encodeURIComponent(email)}`)}
          >
            Enter Reset Code
          </Button>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-4">
          <Input
            label="Email Address"
            name="email"
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
          />
          <Button type="submit" loading={loading} className="w-full" size="lg">
            Send Reset Code
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
