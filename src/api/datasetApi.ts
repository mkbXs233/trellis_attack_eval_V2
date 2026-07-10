import type { Batch, CategoryId, DatasetManifest, DatasetSummary, Sample } from '../types/dataset';
import { stableShuffle } from '../utils/random';
import {
  type DynamicBatchDrawState,
  type GeneratedDrawBatch,
  readDynamicBatchDrawState,
  saveDynamicBatchDrawState
} from '../utils/storage';
import { getJson } from './serverApi';

let manifestPromise: Promise<DatasetManifest> | undefined;

const GROUP_ORDER: CategoryId[] = [
  'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9', 'A10',
  'B1', 'B2', 'B3', 'B4'
];

function getFirstAbsoluteAssetUrl(manifest: DatasetManifest): string | undefined {
  const samples = manifest.samplesByGroup
    ? GROUP_ORDER.flatMap((groupId) => manifest.samplesByGroup[groupId] ?? [])
    : manifest.batches.flatMap((batch) => batch.samples);
  for (const sample of samples) {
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

function deriveSamplesByGroupFromBatches(batches: Batch[]): Record<CategoryId, Sample[]> {
  const grouped = Object.fromEntries(GROUP_ORDER.map((groupId) => [groupId, [] as Sample[]])) as Record<CategoryId, Sample[]>;
  const seenByGroup = Object.fromEntries(GROUP_ORDER.map((groupId) => [groupId, new Set<string>()])) as Record<CategoryId, Set<string>>;

  for (const batch of batches) {
    for (const sample of batch.samples) {
      const groupId = sample.groupId || sample.category;
      if (!GROUP_ORDER.includes(groupId)) continue;
      if (seenByGroup[groupId].has(sample.sampleId)) continue;
      seenByGroup[groupId].add(sample.sampleId);
      grouped[groupId].push({ ...sample, batchId: '' });
    }
  }

  return grouped;
}

async function fetchDatasetManifest(): Promise<DatasetManifest> {
  const manifest = await getJson<DatasetManifest>('/api/dataset/manifest');
  if (!manifest || !Array.isArray(manifest.batches)) {
    throw new Error('真实数据集 manifest 未加载。请确认 Node 服务端已启动，并正确配置 DATASET_ROOT。');
  }
  manifest.samplesByGroup = manifest.samplesByGroup || deriveSamplesByGroupFromBatches(manifest.batches);
  if (!manifest.samplesByGroup || !GROUP_ORDER.every((groupId) => Array.isArray(manifest.samplesByGroup[groupId]) && manifest.samplesByGroup[groupId].length > 0)) {
    throw new Error('真实数据集 manifest 缺少按 14 类组织的样本池。请重新构建并重启 Node 服务端。');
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
  const manifest = await getDatasetManifest();
  const dynamicBatch = getGeneratedDynamicBatch(manifest, batchId);
  if (dynamicBatch) return dynamicBatch;
  return manifest.batches.find((batch) => batch.batchId === batchId);
}

function getManifestDrawKey(manifest: DatasetManifest): string {
  const parts = [
    `seed=${manifest.batchRandomSeed || ''}`,
    ...GROUP_ORDER.map((groupId) => {
      const sampleIds = (manifest.samplesByGroup[groupId] ?? []).map((sample) => sample.sampleId).join(',');
      return `${groupId}:${sampleIds}`;
    })
  ];
  return parts.join('|');
}

function buildGroupQueue(sampleIds: string[], seed: string, groupId: CategoryId, cycle: number, lastSampleId?: string): string[] {
  const queue = stableShuffle(sampleIds, `${seed}:${groupId}:${cycle}`);
  if (queue.length > 1 && lastSampleId && queue[0] === lastSampleId) {
    const swapIndex = queue.findIndex((sampleId) => sampleId !== lastSampleId);
    if (swapIndex > 0) [queue[0], queue[swapIndex]] = [queue[swapIndex], queue[0]];
  }
  return queue;
}

function findSample(samples: Sample[], sampleId: string): Sample | undefined {
  return samples.find((sample) => sample.sampleId === sampleId);
}

function buildBatchFromRecord(manifest: DatasetManifest, record: GeneratedDrawBatch): Batch | undefined {
  const samples: Sample[] = [];
  for (const groupId of GROUP_ORDER) {
    const sampleId = record.sampleIdsByGroup[groupId];
    const sample = sampleId ? findSample(manifest.samplesByGroup[groupId] ?? [], sampleId) : undefined;
    if (!sample) return undefined;
    samples.push({ ...sample, batchId: record.batchId });
  }
  return {
    batchId: record.batchId,
    batchIndex: record.batchIndex,
    samples
  };
}

function getGeneratedDynamicBatch(manifest: DatasetManifest, batchId: string): Batch | undefined {
  if (!batchId.startsWith('draw_')) return undefined;
  const state = readDynamicBatchDrawState(getManifestDrawKey(manifest));
  const record = state.generatedBatches.find((batch) => batch.batchId === batchId);
  return record ? buildBatchFromRecord(manifest, record) : undefined;
}

function drawDynamicBatch(manifest: DatasetManifest, state: DynamicBatchDrawState): { batch: Batch; state: DynamicBatchDrawState } {
  const batchIndex = state.nextDrawIndex;
  const batchId = `draw_${String(batchIndex).padStart(6, '0')}`;
  const sampleIdsByGroup: Record<string, string> = {};
  const nextGroups = { ...state.groups };
  const drawSeed = `${manifest.batchRandomSeed || 'trellis-attack-eval-v2'}:${state.drawSeed}`;

  for (const groupId of GROUP_ORDER) {
    const samples = manifest.samplesByGroup[groupId] ?? [];
    const sampleIds = samples.map((sample) => sample.sampleId);
    const previous = nextGroups[groupId] ?? { queue: [], cycle: 0 };
    let queue = previous.queue.filter((sampleId) => sampleIds.includes(sampleId));
    let cycle = previous.cycle;

    if (queue.length === 0) {
      cycle += 1;
      queue = buildGroupQueue(sampleIds, drawSeed, groupId, cycle, previous.lastSampleId);
    }

    const selectedSampleId = queue.shift();
    if (!selectedSampleId) throw new Error(`真实数据集 ${groupId} 类中没有可抽取样本。`);
    sampleIdsByGroup[groupId] = selectedSampleId;
    nextGroups[groupId] = {
      queue,
      cycle,
      lastSampleId: selectedSampleId
    };
  }

  const record: GeneratedDrawBatch = {
    batchId,
    batchIndex,
    sampleIdsByGroup,
    createdAt: new Date().toISOString()
  };
  const nextState: DynamicBatchDrawState = {
    ...state,
    nextDrawIndex: batchIndex + 1,
    groups: nextGroups,
    generatedBatches: [...state.generatedBatches.filter((batch) => batch.batchId !== batchId), record],
    updatedAt: new Date().toISOString()
  };
  const batch = buildBatchFromRecord(manifest, record);
  if (!batch) throw new Error('动态批次生成失败，请刷新页面后重试。');
  return { batch, state: nextState };
}

export async function getRandomBatch(_excludedBatchIds?: Iterable<string>): Promise<Batch> {
  const manifest = await getDatasetManifest();
  const manifestKey = getManifestDrawKey(manifest);
  const state = readDynamicBatchDrawState(manifestKey);
  const result = drawDynamicBatch(manifest, state);
  saveDynamicBatchDrawState(result.state);
  return result.batch;
}
