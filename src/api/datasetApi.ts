import type { Batch, DatasetManifest, DatasetSummary } from '../types/dataset';
import { shuffleRandom } from '../utils/random';
import {
  getBatchDrawManifestKey,
  readBatchDrawState,
  saveBatchDrawState
} from '../utils/storage';
import { getJson } from './serverApi';

let manifestPromise: Promise<DatasetManifest> | undefined;

function getFirstAbsoluteAssetUrl(manifest: DatasetManifest): string | undefined {
  for (const batch of manifest.batches) {
    for (const sample of batch.samples) {
      const urls = [
        sample.files.oriImage,
        sample.files.advImage,
        sample.files.gtModel,
        sample.files.reconOriModel,
        sample.files.reconAdvModel
      ];
      const found = urls.find((url) => /^https?:\/\//i.test(url));
      if (found) return found;
    }
  }
  return undefined;
}

function addResourceHint(rel: 'dns-prefetch' | 'preconnect', href: string, crossOrigin = false): void {
  if (document.querySelector(`link[rel="${rel}"][href="${href}"]`)) return;
  const link = document.createElement('link');
  link.rel = rel;
  link.href = href;
  if (crossOrigin) link.crossOrigin = 'anonymous';
  document.head.appendChild(link);
}

function preconnectDatasetAssetOrigin(manifest: DatasetManifest): void {
  const firstAssetUrl = getFirstAbsoluteAssetUrl(manifest);
  if (!firstAssetUrl) return;
  try {
    const origin = new URL(firstAssetUrl).origin;
    if (origin === window.location.origin) return;
    addResourceHint('dns-prefetch', origin);
    addResourceHint('preconnect', origin, true);
  } catch {
    // Ignore malformed external asset URLs; regular image/model errors will surface in the UI.
  }
}

async function fetchDatasetManifest(): Promise<DatasetManifest> {
  const manifest = await getJson<DatasetManifest>('/api/dataset/manifest');
  if (!manifest || !Array.isArray(manifest.batches)) {
    throw new Error('真实数据集 manifest 未加载。请确认 Node 服务端已启动，并正确配置 DATASET_ROOT。');
  }
  if (manifest.batches.length === 0) {
    throw new Error('真实数据集 manifest 中没有可评测样本。请检查 DATASET_ROOT 下的数据组目录。');
  }
  preconnectDatasetAssetOrigin(manifest);
  return manifest;
}

export function clearDatasetManifestCache(): void {
  manifestPromise = undefined;
}

export async function getDatasetManifest(): Promise<DatasetManifest> {
  if (!manifestPromise) manifestPromise = fetchDatasetManifest();
  return manifestPromise;
}

export async function getDatasetSummary(): Promise<DatasetSummary> {
  const manifest = await getDatasetManifest();
  return manifest.summary;
}

export async function getBatches(): Promise<Batch[]> {
  const manifest = await getDatasetManifest();
  return manifest.batches;
}

export async function getBatch(batchId: string): Promise<Batch | undefined> {
  const batches = await getBatches();
  return batches.find((batch) => batch.batchId === batchId);
}

function buildRandomQueue(batches: Batch[], lastBatchId?: string): string[] {
  const queue = shuffleRandom(batches.map((batch) => batch.batchId));
  if (queue.length > 1 && lastBatchId && queue[0] === lastBatchId) {
    [queue[0], queue[1]] = [queue[1], queue[0]];
  }
  return queue;
}

function getManifestQueueKey(batches: Batch[]): string {
  return getBatchDrawManifestKey(
    batches.map((batch) => `${batch.batchId}:${batch.samples.map((sample) => sample.sampleId).join(',')}`)
  );
}

export async function getRandomBatch(excludedBatchIds?: Iterable<string>): Promise<Batch> {
  const batches = await getBatches();
  const manifestKey = getManifestQueueKey(batches);
  const state = readBatchDrawState(manifestKey);
  const batchById = new Map(batches.map((batch) => [batch.batchId, batch]));
  const excluded = new Set(excludedBatchIds ?? []);
  let queue = state.queue.filter((batchId) => batchById.has(batchId) && !excluded.has(batchId));

  if (queue.length === 0) {
    const availableBatches = batches.filter((batch) => !excluded.has(batch.batchId));
    queue = buildRandomQueue(availableBatches.length > 0 ? availableBatches : batches, state.lastBatchId);
  }

  const selectedBatchId = queue.shift();
  const selected = selectedBatchId ? batchById.get(selectedBatchId) : undefined;
  if (!selected) throw new Error('真实数据集 manifest 中没有可评测批次。');

  saveBatchDrawState({
    manifestKey,
    queue,
    lastBatchId: selected.batchId,
    cycle: queue.length === 0 ? state.cycle + 1 : state.cycle,
    updatedAt: new Date().toISOString()
  });

  return selected;
}
