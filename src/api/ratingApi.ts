import type { BatchSubmission } from '../types/rating';
import { appendSubmission, readSubmissions } from '../utils/storage';
import { fetchRemoteSubmissions, submitRemoteSubmission } from './serverApi';

export async function submitBatchSubmission(submission: BatchSubmission): Promise<{ ok: boolean; mode: 'local' | 'server'; error?: string }> {
  appendSubmission(submission);

  const remote = await submitRemoteSubmission(submission);
  if (!remote) {
    return { ok: true, mode: 'local' };
  }
  if (!remote.ok) {
    return { ok: false, mode: 'server', error: remote.error || 'server rejected submission' };
  }
  return { ok: true, mode: 'server' };
}

export async function getLocalSubmissions(): Promise<BatchSubmission[]> {
  const remote = await fetchRemoteSubmissions();
  return remote ?? readSubmissions();
}

export async function getRemoteSubmissions(): Promise<BatchSubmission[] | undefined> {
  return fetchRemoteSubmissions();
}
