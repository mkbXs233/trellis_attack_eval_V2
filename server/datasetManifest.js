import fs from 'node:fs/promises';
import path from 'node:path';

const GROUP_ORDER = [
  'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9', 'A10',
  'B1', 'B2', 'B3', 'B4'
];
const GROUP_ORDER_INDEX = new Map(GROUP_ORDER.map((group, index) => [group, index]));
const IMAGE_EXTENSIONS = new Set(['.png', '.jpg', '.jpeg', '.webp']);
const MODEL_EXTENSIONS = new Set(['.glb']);

const SAMPLE_ASSET_ROLES = {
  oriImage: { directory: 'images', extensions: IMAGE_EXTENSIONS },
  advImage: { directory: 'adv_images', extensions: IMAGE_EXTENSIONS },
  gtModel: { directory: 'meshes', extensions: MODEL_EXTENSIONS },
  reconOriModel: { directory: 'clean_meshes', extensions: MODEL_EXTENSIONS },
  reconAdvModel: { directory: 'adv_meshes', extensions: MODEL_EXTENSIONS }
};

export const ALLOWED_DATASET_EXTENSIONS = new Set([
  ...IMAGE_EXTENSIONS,
  ...MODEL_EXTENSIONS
]);

export function parseDatasetGroup(directoryName) {
  const match = directoryName.match(/^(A(?:10|[1-9])|B[1-4])(?:_|$)/);
  return match?.[1];
}

function compareGroups(left, right) {
  return (GROUP_ORDER_INDEX.get(left.groupId) ?? 999) - (GROUP_ORDER_INDEX.get(right.groupId) ?? 999);
}

async function readDirSafe(directory) {
  try {
    return await fs.readdir(directory, { withFileTypes: true });
  } catch {
    return [];
  }
}

function normalizeAssetBaseUrl(assetBaseUrl) {
  if (!assetBaseUrl) return '';
  return assetBaseUrl.replace(/\/+$/, '');
}

function toUrlPath(relativePath, assetBaseUrl = '') {
  const encodedPath = relativePath.split(path.sep).map(encodeURIComponent).join('/');
  const normalizedBaseUrl = normalizeAssetBaseUrl(assetBaseUrl);
  return normalizedBaseUrl
    ? `${normalizedBaseUrl}/${encodedPath}`
    : `/dataset-assets/${encodedPath}`;
}

function relativeAsset(datasetRoot, filePath) {
  return path.relative(datasetRoot, filePath);
}

async function collectRoleFiles(directory, extensions) {
  const entries = await readDirSafe(directory);
  const files = new Map();
  for (const entry of entries.sort((left, right) => left.name.localeCompare(right.name, 'en'))) {
    if (!entry.isFile() || entry.name.startsWith('.')) continue;
    const extension = path.extname(entry.name).toLowerCase();
    if (!extensions.has(extension)) continue;
    const key = path.basename(entry.name, extension);
    if (!files.has(key)) {
      const filePath = path.join(directory, entry.name);
      const stat = await fs.stat(filePath);
      files.set(key, { filePath, sizeBytes: stat.size });
    }
  }
  return files;
}

function buildSampleFromAssets({ key, assets, groupId, groupDirectory, groupName, datasetRoot, index, assetBaseUrl }) {
  const oriImagePath = relativeAsset(datasetRoot, assets.oriImage.filePath);
  const advImagePath = relativeAsset(datasetRoot, assets.advImage.filePath);
  const gtModelPath = relativeAsset(datasetRoot, assets.gtModel.filePath);
  const reconOriModelPath = relativeAsset(datasetRoot, assets.reconOriModel.filePath);
  const reconAdvModelPath = relativeAsset(datasetRoot, assets.reconAdvModel.filePath);

  return {
    sampleId: `${groupId}_${key}`,
    category: groupId,
    groupId,
    groupName,
    groupDirectory,
    index,
    batchId: '',
    files: {
      oriImage: toUrlPath(oriImagePath, assetBaseUrl),
      advImage: toUrlPath(advImagePath, assetBaseUrl),
      gtModel: toUrlPath(gtModelPath, assetBaseUrl),
      reconOriModel: toUrlPath(reconOriModelPath, assetBaseUrl),
      reconAdvModel: toUrlPath(reconAdvModelPath, assetBaseUrl),
      oriImagePath,
      advImagePath,
      gtModelPath,
      reconOriModelPath,
      reconAdvModelPath,
      sizes: {
        oriImage: assets.oriImage.sizeBytes,
        advImage: assets.advImage.sizeBytes,
        gtModel: assets.gtModel.sizeBytes,
        reconOriModel: assets.reconOriModel.sizeBytes,
        reconAdvModel: assets.reconAdvModel.sizeBytes
      }
    },
    metadata: {
      objectName: key,
      sourceDataset: groupDirectory,
      notes: 'complete real dataset sample'
    }
  };
}

async function scanGroup({ datasetRoot, groupDirectory, groupId, assetBaseUrl }) {
  const groupPath = path.join(datasetRoot, groupDirectory);
  const groupName = groupDirectory.replace(`${groupId}_`, '').replace(/_/g, ' ') || groupId;

  const roleFiles = {};
  for (const [role, config] of Object.entries(SAMPLE_ASSET_ROLES)) {
    roleFiles[role] = await collectRoleFiles(path.join(groupPath, config.directory), config.extensions);
  }

  const sampleKeys = [...roleFiles.oriImage.keys()]
    .filter((key) => Object.values(roleFiles).every((files) => files.has(key)))
    .sort((left, right) => left.localeCompare(right, 'en'));

  const samples = sampleKeys
    .map((key, index) => buildSampleFromAssets({
      key,
      assets: Object.fromEntries(
        Object.entries(roleFiles).map(([role, files]) => [role, files.get(key)])
      ),
      groupId,
      groupDirectory,
      groupName,
      datasetRoot,
      index: index + 1,
      assetBaseUrl
    }));

  return {
    groupId,
    groupName,
    directory: groupDirectory,
    sampleCount: samples.length,
    samples
  };
}

function hashSeed(value) {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

function createSeededRandom(seed) {
  let state = hashSeed(seed) || 1;
  return () => {
    state += 0x6D2B79F5;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffleSamples(samples, seed) {
  const shuffled = [...samples];
  const random = createSeededRandom(seed);
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const swapIndex = Math.floor(random() * (index + 1));
    [shuffled[index], shuffled[swapIndex]] = [shuffled[swapIndex], shuffled[index]];
  }
  return shuffled;
}

function buildSeededGroups(groups, batchRandomSeed) {
  return groups.map((group) => ({
    ...group,
    samples: shuffleSamples(group.samples, `${batchRandomSeed}:${group.groupId}`)
  }));
}

function buildBatchesFromSeededGroups(seededGroups) {
  if (seededGroups.length === 0) return [];
  const batchCount = Math.min(...seededGroups.map((group) => group.samples.length));
  const batches = [];
  for (let offset = 0; offset < batchCount; offset += 1) {
    const batchIndex = offset + 1;
    const batchId = `batch_${String(batchIndex).padStart(3, '0')}`;
    batches.push({
      batchId,
      batchIndex,
      samples: seededGroups.map((group) => ({
        ...group.samples[offset],
        batchId
      }))
    });
  }
  return batches;
}

function buildSamplesByGroup(seededGroups) {
  return Object.fromEntries(
    seededGroups.map((group) => [group.groupId, group.samples])
  );
}

export async function buildDatasetManifest({ datasetRoot, batchRandomSeed = 'trellis-attack-eval-v2', assetBaseUrl = '' }) {
  const absoluteRoot = path.resolve(datasetRoot);
  const normalizedAssetBaseUrl = normalizeAssetBaseUrl(assetBaseUrl);
  const entries = await readDirSafe(absoluteRoot);
  const groupDirectories = entries
    .filter((entry) => entry.isDirectory())
    .map((entry) => ({ directory: entry.name, groupId: parseDatasetGroup(entry.name) }))
    .filter((entry) => entry.groupId)
    .sort(compareGroups);

  const groups = [];
  for (const group of groupDirectories) {
    const scanned = await scanGroup({
      datasetRoot: absoluteRoot,
      groupDirectory: group.directory,
      groupId: group.groupId,
      assetBaseUrl: normalizedAssetBaseUrl
    });
    groups.push(scanned);
  }

  const presentGroupIds = new Set(groups.map((group) => group.groupId));
  const missingGroupIds = GROUP_ORDER.filter((groupId) => !presentGroupIds.has(groupId));
  const duplicateGroupIds = groups
    .map((group) => group.groupId)
    .filter((groupId, index, groupIds) => groupIds.indexOf(groupId) !== index);
  const emptyGroupIds = groups.filter((group) => group.sampleCount === 0).map((group) => group.groupId);
  if (missingGroupIds.length > 0 || duplicateGroupIds.length > 0 || emptyGroupIds.length > 0) {
    const details = [
      missingGroupIds.length > 0 ? `missing groups: ${missingGroupIds.join(', ')}` : undefined,
      duplicateGroupIds.length > 0 ? `duplicate groups: ${[...new Set(duplicateGroupIds)].join(', ')}` : undefined,
      emptyGroupIds.length > 0 ? `empty groups: ${emptyGroupIds.join(', ')}` : undefined
    ].filter(Boolean).join('; ');
    throw new Error(`DATASET_ROOT must contain non-empty A1-A10 and B1-B4 groups (${details})`);
  }

  const samples = groups.flatMap((group) => group.samples);
  const seededGroups = buildSeededGroups(groups, batchRandomSeed);
  const batches = buildBatchesFromSeededGroups(seededGroups);
  const samplesByGroup = buildSamplesByGroup(seededGroups);
  const samplesPerBatch = GROUP_ORDER.length;
  const samplesPerCategory = groups.length > 0
    ? Math.min(...groups.map((group) => group.sampleCount))
    : 0;

  return {
    generatedAt: new Date().toISOString(),
    datasetRoot: absoluteRoot,
    assetBaseUrl: normalizedAssetBaseUrl || undefined,
    batchRandomSeed,
    samplesPerBatch,
    groups: groups.map(({ samples: _samples, ...group }) => group),
    samplesByGroup,
    summary: {
      categoryCount: groups.length,
      samplesPerCategory,
      totalSamples: samples.length,
      samplesPerBatch,
      totalBatches: batches.length,
      batchMode: 'stratified-random',
      demoMode: false
    },
    batches
  };
}
