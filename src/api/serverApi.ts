import type { BatchSubmission } from '../types/rating';

const rawBase = import.meta.env.VITE_API_BASE_URL as string | undefined;
const API_BASE = rawBase === undefined ? '' : rawBase.replace(/\/$/, '');

async function postJson<T>(path: string, payload: unknown): Promise<T | undefined> {
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      keepalive: path.includes('/session/leave')
    });
    if (!response.ok) return undefined;
    return (await response.json()) as T;
  } catch {
    return undefined;
  }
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
  return postJson('/api/submissions', submission);
}

export async function fetchRemoteSubmissions(): Promise<BatchSubmission[] | undefined> {
  const result = await getJson<{ submissions: BatchSubmission[] }>('/api/submissions');
  return result?.submissions;
}
