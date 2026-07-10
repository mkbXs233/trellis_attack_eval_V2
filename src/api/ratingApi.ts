import type { BatchSubmission } from '../types/rating';
import { appendSubmission, readSubmissions } from '../utils/storage';
import { fetchRemoteSubmissions, submitRemoteSubmission } from './serverApi';

export async function submitBatchSubmission(submission: BatchSubmission): Promise<{ ok: boolean; mode: 'local' | 'server'; error?: string }> {
  let localSaved = true;
  try {
    appendSubmission(submission);
  } catch {
    localSaved = false;
    // Local backup is best effort; do not block the server write path on mobile storage failures.
  }

  const remote = await submitRemoteSubmission(submission);
  if (!remote) {
    return {
      ok: false,
      mode: 'local',
      error: localSaved ? '服务器无响应或移动网络中断' : '服务器无响应，且浏览器本地备份失败'
    };
  }
  if (!remote.ok) {
    return { ok: false, mode: 'server', error: remote.error || 'server rejected submission' };
  }
  return { ok: true, mode: 'server' };
}

function mergeSubmissions(primary: BatchSubmission[] = [], secondary: BatchSubmission[] = []): BatchSubmission[] {
  const byId = new Map<string, BatchSubmission>();
  for (const submission of [...primary, ...secondary]) {
    if (!byId.has(submission.evaluationId)) byId.set(submission.evaluationId, submission);
  }
  return [...byId.values()].sort((a, b) => {
    const aTime = Date.parse(a.submittedAt);
    const bTime = Date.parse(b.submittedAt);
    return (Number.isFinite(bTime) ? bTime : 0) - (Number.isFinite(aTime) ? aTime : 0);
  });
}

export async function getLocalSubmissions(): Promise<BatchSubmission[]> {
  const local = readSubmissions();
  const remote = await fetchRemoteSubmissions();
  return mergeSubmissions(remote, local);
}

export async function syncLocalSubmissionsToRemote(): Promise<{ submitted: number; failed: number }> {
  const local = readSubmissions();
  let submitted = 0;
  let failed = 0;

  for (const submission of local) {
    const result = await submitRemoteSubmission(submission);
    if (result?.ok) submitted += 1;
    else failed += 1;
  }

  return { submitted, failed };
}

export async function getRemoteSubmissions(): Promise<BatchSubmission[] | undefined> {
  return fetchRemoteSubmissions();
}
