import type { BatchSubmission, SampleRatingDraft } from '../types/rating';

const STORAGE_PREFIX = 'trellis_attack_eval_v1';
const SESSION_ROTATION_MS = 1000 * 60 * 60 * 2;

type StoredSession = {
  id: string;
  createdAt: number;
};

export type BatchDrawState = {
  manifestKey: string;
  queue: string[];
  lastBatchId?: string;
  cycle: number;
  updatedAt: string;
};

export type DrawGroupState = {
  queue: string[];
  cycle: number;
  lastSampleId?: string;
};

export type GeneratedDrawBatch = {
  batchId: string;
  batchIndex: number;
  sampleIdsByGroup: Record<string, string>;
  createdAt: string;
};

export type DynamicBatchDrawState = {
  version: 2;
  manifestKey: string;
  drawSeed: string;
  nextDrawIndex: number;
  groups: Record<string, DrawGroupState>;
  generatedBatches: GeneratedDrawBatch[];
  updatedAt: string;
};

function safeGetItem(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeSetItem(key: string, value: string): boolean {
  try {
    localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

function safeRemoveItem(key: string): void {
  try {
    localStorage.removeItem(key);
  } catch {
    // Ignore storage errors; remote submission should still proceed.
  }
}

function createSessionId(): string {
  return `session_${globalThis.crypto?.randomUUID?.() || Math.random().toString(36).slice(2)}`;
}

function sessionKey(): string {
  return `${STORAGE_PREFIX}:session_id`;
}

function readStoredSession(): StoredSession | undefined {
  const raw = safeGetItem(sessionKey());
  if (!raw) return undefined;
  try {
    const parsed = JSON.parse(raw) as StoredSession;
    if (parsed && typeof parsed.id === 'string' && Number.isFinite(parsed.createdAt)) return parsed;
  } catch {
    return undefined;
  }
  return undefined;
}

function writeStoredSession(session: StoredSession): void {
  safeSetItem(sessionKey(), JSON.stringify(session));
}

export function getSessionId(): string {
  const now = Date.now();
  const existing = readStoredSession();
  if (existing && now - existing.createdAt < SESSION_ROTATION_MS) return existing.id;

  const created = { id: createSessionId(), createdAt: now };
  writeStoredSession(created);
  return created.id;
}

export function rotateSessionId(): string {
  const created = { id: createSessionId(), createdAt: Date.now() };
  writeStoredSession(created);
  return created.id;
}

export function getBatchStartedAt(batchId: string): string {
  const key = `${STORAGE_PREFIX}:started:${batchId}`;
  const existing = safeGetItem(key);
  if (existing) return existing;
  const now = new Date().toISOString();
  safeSetItem(key, now);
  return now;
}

export function saveLastBatchIndex(index: number): void {
  safeSetItem(`${STORAGE_PREFIX}:last_batch_index`, String(index));
}

export function readLastBatchIndex(): number | undefined {
  const value = safeGetItem(`${STORAGE_PREFIX}:last_batch_index`);
  if (value === null) return undefined;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : undefined;
}

function draftKey(batchId: string): string {
  return `${STORAGE_PREFIX}:draft:${batchId}`;
}

export function readDraft(batchId: string): Record<string, SampleRatingDraft> {
  const raw = safeGetItem(draftKey(batchId));
  if (!raw) return {};
  try {
    return JSON.parse(raw) as Record<string, SampleRatingDraft>;
  } catch {
    return {};
  }
}

export function saveDraft(batchId: string, draft: Record<string, SampleRatingDraft>): void {
  safeSetItem(draftKey(batchId), JSON.stringify(draft));
}

export function clearDraft(batchId: string): void {
  safeRemoveItem(draftKey(batchId));
}

export function readSubmissions(): BatchSubmission[] {
  const raw = safeGetItem(`${STORAGE_PREFIX}:submissions`);
  if (!raw) return [];
  try {
    return JSON.parse(raw) as BatchSubmission[];
  } catch {
    return [];
  }
}

export function appendSubmission(submission: BatchSubmission): BatchSubmission[] {
  const submissions = readSubmissions();
  const next = [
    submission,
    ...submissions.filter((item) => item.evaluationId !== submission.evaluationId)
  ];
  if (!safeSetItem(`${STORAGE_PREFIX}:submissions`, JSON.stringify(next))) {
    throw new Error('Failed to write submission backup to localStorage');
  }
  return next;
}

export function getBatchDrawManifestKey(batchIds: string[]): string {
  return batchIds.join('|');
}

function batchDrawKey(): string {
  return `${STORAGE_PREFIX}:batch_draw_state`;
}

export function readBatchDrawState(manifestKey: string): BatchDrawState {
  const empty: BatchDrawState = {
    manifestKey,
    queue: [],
    cycle: 0,
    updatedAt: new Date().toISOString()
  };
  const raw = safeGetItem(batchDrawKey());
  if (!raw) return empty;
  try {
    const parsed = JSON.parse(raw) as BatchDrawState;
    if (
      parsed &&
      parsed.manifestKey === manifestKey &&
      Array.isArray(parsed.queue) &&
      parsed.queue.every((id) => typeof id === 'string')
    ) {
      return {
        manifestKey,
        queue: parsed.queue,
        lastBatchId: typeof parsed.lastBatchId === 'string' ? parsed.lastBatchId : undefined,
        cycle: Number.isFinite(parsed.cycle) ? parsed.cycle : 0,
        updatedAt: typeof parsed.updatedAt === 'string' ? parsed.updatedAt : empty.updatedAt
      };
    }
  } catch {
    return empty;
  }
  return empty;
}

export function saveBatchDrawState(state: BatchDrawState): void {
  safeSetItem(batchDrawKey(), JSON.stringify({
    ...state,
    updatedAt: new Date().toISOString()
  }));
}

function dynamicBatchDrawKey(): string {
  return `${STORAGE_PREFIX}:dynamic_batch_draw_state_v2`;
}

function createDrawSeed(): string {
  return globalThis.crypto?.randomUUID?.() || `draw_${Date.now()}_${Math.random().toString(36).slice(2)}`;
}

export function createDynamicBatchDrawState(manifestKey: string): DynamicBatchDrawState {
  return {
    version: 2,
    manifestKey,
    drawSeed: createDrawSeed(),
    nextDrawIndex: 1,
    groups: {},
    generatedBatches: [],
    updatedAt: new Date().toISOString()
  };
}

export function readDynamicBatchDrawState(manifestKey: string): DynamicBatchDrawState {
  const raw = safeGetItem(dynamicBatchDrawKey());
  if (!raw) return createDynamicBatchDrawState(manifestKey);

  try {
    const parsed = JSON.parse(raw) as DynamicBatchDrawState;
    if (
      parsed &&
      parsed.version === 2 &&
      parsed.manifestKey === manifestKey &&
      typeof parsed.drawSeed === 'string' &&
      Number.isInteger(parsed.nextDrawIndex) &&
      parsed.nextDrawIndex > 0 &&
      parsed.groups &&
      typeof parsed.groups === 'object' &&
      Array.isArray(parsed.generatedBatches)
    ) {
      return parsed;
    }
  } catch {
    return createDynamicBatchDrawState(manifestKey);
  }

  return createDynamicBatchDrawState(manifestKey);
}

export function saveDynamicBatchDrawState(state: DynamicBatchDrawState): void {
  safeSetItem(dynamicBatchDrawKey(), JSON.stringify({
    ...state,
    updatedAt: new Date().toISOString()
  }));
}
