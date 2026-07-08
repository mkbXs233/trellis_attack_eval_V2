#!/usr/bin/env node
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildDatasetManifest } from '../server/datasetManifest.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, '..');

const ASSET_ROLES = [
  ['oriImage', 'oriImagePath'],
  ['advImage', 'advImagePath'],
  ['gtModel', 'gtModelPath'],
  ['reconOriModel', 'reconOriModelPath'],
  ['reconAdvModel', 'reconAdvModelPath']
];

function usage() {
  console.error(`Usage:
  node scripts/cdn_assets.js manifest [--base-url URL] [--output FILE]
  node scripts/cdn_assets.js validate --base-url URL [--sample N | --all] [--timeout-ms N]

Environment:
  DATASET_ROOT              defaults to ./data
  DATASET_ASSET_BASE_URL    used as --base-url when omitted
`);
}

function parseArgs(argv) {
  const options = { command: argv[2], sample: 24, all: false, timeoutMs: 10000 };
  for (let index = 3; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === '--base-url') options.baseUrl = argv[++index];
    else if (arg === '--output') options.output = argv[++index];
    else if (arg === '--sample') options.sample = Number(argv[++index]);
    else if (arg === '--all') options.all = true;
    else if (arg === '--timeout-ms') options.timeoutMs = Number(argv[++index]);
    else if (arg === '--help' || arg === '-h') options.help = true;
    else throw new Error(`Unknown argument: ${arg}`);
  }
  return options;
}

function normalizeBaseUrl(value) {
  return (value || '').replace(/\/+$/, '');
}

function contentTypeFor(relativePath) {
  const extension = path.extname(relativePath).toLowerCase();
  if (extension === '.glb') return 'model/gltf-binary';
  if (extension === '.png') return 'image/png';
  if (extension === '.jpg' || extension === '.jpeg') return 'image/jpeg';
  if (extension === '.webp') return 'image/webp';
  return 'application/octet-stream';
}

async function collectAssets({ baseUrl = '' } = {}) {
  const datasetRoot = path.resolve(process.env.DATASET_ROOT || path.join(projectRoot, 'data'));
  const normalizedBaseUrl = normalizeBaseUrl(baseUrl || process.env.DATASET_ASSET_BASE_URL || '');
  const manifest = await buildDatasetManifest({
    datasetRoot,
    batchRandomSeed: process.env.BATCH_RANDOM_SEED || 'trellis-attack-eval-v2',
    assetBaseUrl: normalizedBaseUrl
  });

  const assetsByPath = new Map();
  for (const batch of manifest.batches) {
    for (const sample of batch.samples) {
      for (const [role, pathField] of ASSET_ROLES) {
        const relativePath = sample.files[pathField];
        if (!relativePath || assetsByPath.has(relativePath)) continue;
        assetsByPath.set(relativePath, {
          role,
          group: sample.groupId || sample.category,
          sampleId: sample.sampleId,
          relativePath,
          url: sample.files[role],
          sizeBytes: sample.files.sizes?.[role] ?? null,
          contentType: contentTypeFor(relativePath)
        });
      }
    }
  }

  const assets = [...assetsByPath.values()]
    .sort((left, right) => left.relativePath.localeCompare(right.relativePath, 'en'));

  return {
    generatedAt: new Date().toISOString(),
    datasetRoot,
    assetBaseUrl: normalizedBaseUrl || null,
    summary: {
      categoryCount: manifest.summary.categoryCount,
      totalBatches: manifest.summary.totalBatches,
      totalAssets: assets.length,
      totalBytes: assets.reduce((sum, asset) => sum + (asset.sizeBytes || 0), 0)
    },
    assets
  };
}

function selectAssetsForValidation(assets, { all, sample }) {
  if (all || sample >= assets.length) return assets;
  const count = Math.max(1, Number.isFinite(sample) ? Math.floor(sample) : 24);
  if (count >= assets.length) return assets;

  const selected = [];
  const used = new Set();
  for (let index = 0; index < count; index += 1) {
    const assetIndex = Math.floor(index * assets.length / count);
    if (!used.has(assetIndex)) {
      selected.push(assets[assetIndex]);
      used.add(assetIndex);
    }
  }
  return selected;
}

async function head(url, timeoutMs) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { method: 'HEAD', signal: controller.signal });
  } finally {
    clearTimeout(timeout);
  }
}

function includesHeader(headers, name, expected) {
  return (headers.get(name) || '').toLowerCase().includes(expected.toLowerCase());
}

async function validateAsset(asset, timeoutMs) {
  const failures = [];
  let response;
  try {
    response = await head(asset.url, timeoutMs);
  } catch (error) {
    return [`HEAD failed: ${error instanceof Error ? error.message : String(error)}`];
  }

  if (!response.ok) failures.push(`status ${response.status}`);
  if (!includesHeader(response.headers, 'content-type', asset.contentType)) {
    failures.push(`content-type expected ${asset.contentType}, got ${response.headers.get('content-type') || '(missing)'}`);
  }

  const contentLength = Number(response.headers.get('content-length'));
  if (!Number.isFinite(contentLength)) failures.push('content-length missing');
  else if (asset.sizeBytes !== null && contentLength !== asset.sizeBytes) {
    failures.push(`content-length expected ${asset.sizeBytes}, got ${contentLength}`);
  }

  const cacheControl = response.headers.get('cache-control') || '';
  if (!/max-age=(31536000|[3-9][0-9]{7,})/i.test(cacheControl) && !/immutable/i.test(cacheControl)) {
    failures.push(`cache-control not long-lived: ${cacheControl || '(missing)'}`);
  }

  const cors = response.headers.get('access-control-allow-origin') || '';
  if (!cors) failures.push('access-control-allow-origin missing');

  if (!includesHeader(response.headers, 'accept-ranges', 'bytes')) {
    failures.push(`accept-ranges expected bytes, got ${response.headers.get('accept-ranges') || '(missing)'}`);
  }

  return failures;
}

async function runManifest(options) {
  const data = await collectAssets({ baseUrl: options.baseUrl });
  const output = `${JSON.stringify(data, null, 2)}\n`;
  if (options.output) await fs.writeFile(path.resolve(options.output), output, 'utf8');
  else process.stdout.write(output);
}

async function runValidate(options) {
  const baseUrl = normalizeBaseUrl(options.baseUrl || process.env.DATASET_ASSET_BASE_URL || '');
  if (!baseUrl) throw new Error('validate requires --base-url or DATASET_ASSET_BASE_URL');

  const data = await collectAssets({ baseUrl });
  const assets = selectAssetsForValidation(data.assets, options);
  let failed = 0;
  for (const asset of assets) {
    const failures = await validateAsset(asset, options.timeoutMs);
    if (failures.length === 0) {
      console.log(`PASS ${asset.relativePath}`);
    } else {
      failed += 1;
      console.error(`FAIL ${asset.relativePath}`);
      for (const failure of failures) console.error(`  - ${failure}`);
    }
  }

  console.log(`Checked ${assets.length}/${data.assets.length} assets from ${baseUrl}; failures=${failed}`);
  if (failed > 0) process.exitCode = 1;
}

async function main() {
  const options = parseArgs(process.argv);
  if (options.help || !options.command) {
    usage();
    return;
  }
  if (options.command === 'manifest') await runManifest(options);
  else if (options.command === 'validate') await runValidate(options);
  else {
    usage();
    throw new Error(`Unknown command: ${options.command}`);
  }
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exit(1);
});
