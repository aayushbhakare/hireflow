const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

export function getCookie(name) {
  const parts = document.cookie ? document.cookie.split('; ') : [];
  for (const part of parts) {
    const idx = part.indexOf('=');
    if (idx > 0 && part.slice(0, idx) === name) {
      return decodeURIComponent(part.slice(idx + 1));
    }
  }
  return '';
}

let csrfPromise = null;
export async function ensureCsrfCookie() {
  const existing = getCookie('csrftoken');
  if (existing) return existing;
  if (!csrfPromise) {
    csrfPromise = fetch('/api/auth/csrf/', { credentials: 'include' })
      .then(() => getCookie('csrftoken'))
      .finally(() => {
        csrfPromise = null;
      });
  }
  return csrfPromise;
}

export async function apiFetch(url, options = {}) {
  const method = (options.method || 'GET').toUpperCase();
  const headers = new Headers(options.headers || {});
  const isFormData = options.body instanceof FormData;

  if (UNSAFE_METHODS.has(method)) {
    const token = await ensureCsrfCookie();
    if (token) headers.set('X-CSRFToken', token);
  }
  if (!isFormData && options.body && typeof options.body === 'object' && !(options.body instanceof Blob)) {
    if (!headers.has('Content-Type')) headers.set('Content-Type', 'application/json');
    options = { ...options, body: JSON.stringify(options.body) };
  } else if (typeof options.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const response = await fetch(url, {
    credentials: 'include',
    ...options,
    method,
    headers,
  });

  if (response.status === 204) {
    return { ok: true, status: 204, data: null };
  }

  const contentType = response.headers.get('content-type') || '';
  const data = contentType.includes('application/json') ? await response.json().catch(() => null) : null;
  return { ok: response.ok, status: response.status, data, response };
}

export async function apiJson(url, options = {}) {
  const res = await apiFetch(url, options);
  if (!res.ok) {
    const err = new Error(formatError(res.data, `Request failed (${res.status}).`));
    err.status = res.status;
    err.data = res.data;
    throw err;
  }
  return res.data;
}

export function formatError(data, fallback = 'Request failed. Please try again.') {
  if (!data) return fallback;
  if (typeof data === 'string') return data;
  if (data.detail) return Array.isArray(data.detail) ? data.detail.join(' ') : String(data.detail);
  const parts = [];
  for (const [k, v] of Object.entries(data)) {
    if (k === 'code' || k === 'details') continue;
    const msg = Array.isArray(v) ? v.join(' ') : typeof v === 'object' && v ? formatError(v, '') : String(v);
    if (msg) parts.push(k === 'non_field_errors' ? msg : `${k.replaceAll('_', ' ')}: ${msg}`);
  }
  return parts.length ? parts.join(' ') : fallback;
}

export function safeExternalUrl(url) {
  if (typeof url !== 'string') return null;
  const cleaned = url.trim();
  if (!cleaned || /[\x00-\x1f\x7f]/.test(cleaned)) return null;
  try {
    const parsed = new URL(cleaned);
    if (parsed.protocol !== 'https:' || parsed.username || parsed.password) return null;
    return parsed.toString();
  } catch {
    return null;
  }
}

export function safeNextUrl(raw) {
  const next = String(raw || '').trim();
  if (next.startsWith('/') && !next.startsWith('//') && !next.startsWith('/\\')) {
    return next;
  }
  return '/';
}

export function formatDate(iso, withTime = true) {
  if (!iso) return 'Unknown';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 'Unknown';
  return withTime
    ? d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
    : d.toLocaleDateString(undefined, { dateStyle: 'medium' });
}

export function formatFileSize(bytes) {
  if (!bytes || Number.isNaN(Number(bytes))) return '0 KB';
  const n = Number(bytes);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

export function titleCase(val) {
  return String(val || '')
    .replaceAll('_', ' ')
    .replace(/\b\w/g, (m) => m.toUpperCase());
}
