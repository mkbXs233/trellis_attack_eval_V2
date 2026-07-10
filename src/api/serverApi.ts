import type { BatchSubmission } from '../types/rating';

const rawBase = import.meta.env.VITE_API_BASE_URL as string | undefined;
const API_BASE = rawBase === undefined ? '' : rawBase.replace(/\/$/, '');
const KEEPALIVE_BODY_LIMIT = 60 * 1024;

type PostJsonOptions = {
  keepalive?: boolean;
  retries?: number;
  timeoutMs?: number;
};

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function parseJson<T>(text: string): T | undefined {
  if (!text) return undefined;
  try {
    return JSON.parse(text) as T;
  } catch {
    return undefined;
  }
}

async function postJson<T>(path: string, payload: unknown, options: PostJsonOptions = {}): Promise<T | undefined> {
  const body = JSON.stringify(payload);
  const attempts = Math.max(1, (options.retries ?? 0) + 1);

  for (let attempt = 0; attempt < attempts; attempt += 1) {
    const controller = options.timeoutMs ? new AbortController() : undefined;
    const timeout = controller && options.timeoutMs
      ? window.setTimeout(() => controller.abort(), options.timeoutMs)
      : undefined;

    try {
      const response = await fetch(`${API_BASE}${path}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body,
        cache: 'no-store',
        credentials: 'same-origin',
        keepalive: Boolean(options.keepalive && body.length <= KEEPALIVE_BODY_LIMIT),
        signal: controller?.signal
      });
      const text = await response.text();
      const parsed = parseJson<T>(text);
      if (response.ok) return parsed;
      if (response.status >= 400 && response.status < 500 && parsed) return parsed;
    } catch {
      // Retry below; the caller decides how to surface a final failure.
    } finally {
      if (timeout !== undefined) window.clearTimeout(timeout);
    }

    if (attempt < attempts - 1) await delay(500 * (attempt + 1));
  }

  return undefined;
}

export async function getJson<T>(path: string): Promise<T | undefined> {
  try {
    const response = await fetch(`${API_BASE}${path}`);
    if (!response.ok) return undefined;
    return (await response.json()) as T;
  } catch {
    return undefined;
  }
}

export type RemoteSessionState = {
  ok: boolean;
  remoteAvailable: boolean;
  activeUsers?: number;
  maxUsers?: number;
  reason?: string;
};

export async function joinRemoteSession(sessionId: string): Promise<RemoteSessionState> {
  const result = await postJson<{ ok: boolean; activeUsers: number; maxUsers: number; reason?: string }>('/api/session/join', { sessionId });
  if (!result) return { ok: true, remoteAvailable: false };
  return { ...result, remoteAvailable: true };
}

export async function heartbeatRemoteSession(sessionId: string): Promise<void> {
  await postJson('/api/session/heartbeat', { sessionId });
}

export function leaveRemoteSession(sessionId: string): void {
  const payload = JSON.stringify({ sessionId });
  if (navigator.sendBeacon) {
    const blob = new Blob([payload], { type: 'application/json' });
    navigator.sendBeacon(`${API_BASE}/api/session/leave`, blob);
    return;
  }
  void postJson('/api/session/leave', { sessionId });
}

export async function submitRemoteSubmission(submission: BatchSubmission): Promise<{ ok: boolean; error?: string } | undefined> {
  return postJson('/api/submissions', submission, {
    keepalive: true,
    retries: 2,
    timeoutMs: 20000
  });
}

export async function fetchRemoteSubmissions(): Promise<BatchSubmission[] | undefined> {
  const result = await getJson<{ submissions: BatchSubmission[] }>('/api/submissions');
  return result?.submissions;
}
