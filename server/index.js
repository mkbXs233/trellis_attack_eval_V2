import compression from 'compression';
import express from 'express';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ALLOWED_DATASET_EXTENSIONS, buildDatasetManifest, parseDatasetGroup } from './datasetManifest.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const projectRoot = path.resolve(__dirname, '..');
const distDir = path.join(projectRoot, 'dist');
const dataDir = process.env.DATA_DIR ? path.resolve(process.env.DATA_DIR) : path.join(projectRoot, 'data');
const datasetRoot = process.env.DATASET_ROOT ? path.resolve(process.env.DATASET_ROOT) : path.join(projectRoot, 'data');
const datasetAssetBaseUrl = (process.env.DATASET_ASSET_BASE_URL || '').replace(/\/+$/, '');
const submissionsJsonFile = path.join(dataDir, 'submissions.json');
const submissionsJsonlFile = path.join(dataDir, 'submissions.jsonl');

const app = express();
const port = Number(process.env.PORT || 8787);
const maxUsers = Number(process.env.MAX_CONCURRENT_USERS || 99);
const sessionTtlMs = Number(process.env.SESSION_TTL_MS || 1000 * 60 * 3);
const batchRandomSeed = process.env.BATCH_RANDOM_SEED || 'trellis-attack-eval-v2';
const activeSessions = new Map();
let submissionWriteQueue = Promise.resolve();

const CURRENT_ITEMS_PER_BATCH = 14;
const LEGACY_ITEM_COUNTS = new Set([14, 16]);
const STEALTH_JUDGMENTS = new Set(['identical', 'similar', 'different']);
const CONFIDENCE_LEVELS = new Set(['very_confident', 'fairly_confident', 'uncertain']);
const ATTACK_EFFECTIVENESS_JUDGMENTS = new Set([
  'completely_different',
  'somewhat_different',
  'no_obvious_difference'
]);
const IMAGE_SLOT_IDS = new Set(['imageA', 'imageB']);
const IMAGE_KINDS = new Set(['ori', 'adv']);

app.use(compression());
app.use(express.json({ limit: '8mb' }));
app.use((req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'same-origin');
  next();
});
app.use('/api', (req, res, next) => {
  res.setHeader('Cache-Control', 'no-store');
  next();
});

function pruneSessions() {
  const now = Date.now();
  for (const [sessionId, lastSeen] of activeSessions.entries()) {
    if (now - lastSeen > sessionTtlMs) activeSessions.delete(sessionId);
  }
}

function normalizeSessionId(value) {
  return typeof value === 'string' && value.length > 0 ? value.slice(0, 160) : undefined;
}

app.get('/api/health', (req, res) => {
  pruneSessions();
  res.json({ ok: true, activeUsers: activeSessions.size, maxUsers, datasetRoot, datasetAssetBaseUrl, batchRandomSeed });
});

app.post('/api/session/join', (req, res) => {
  pruneSessions();
  const sessionId = normalizeSessionId(req.body?.sessionId);
  if (!sessionId) return res.status(400).json({ ok: false, reason: 'missing sessionId', activeUsers: activeSessions.size, maxUsers });
  if (!activeSessions.has(sessionId) && activeSessions.size >= maxUsers) {
    return res.status(429).json({ ok: false, reason: 'capacity_full', activeUsers: activeSessions.size, maxUsers });
  }
  activeSessions.set(sessionId, Date.now());
  res.json({ ok: true, activeUsers: activeSessions.size, maxUsers });
});

app.post('/api/session/heartbeat', (req, res) => {
  pruneSessions();
  const sessionId = normalizeSessionId(req.body?.sessionId);
  if (sessionId && activeSessions.has(sessionId)) activeSessions.set(sessionId, Date.now());
  res.json({ ok: true, activeUsers: activeSessions.size, maxUsers });
});

app.post('/api/session/leave', (req, res) => {
  const sessionId = normalizeSessionId(req.body?.sessionId);
  if (sessionId) activeSessions.delete(sessionId);
  res.json({ ok: true, activeUsers: activeSessions.size, maxUsers });
});

async function pathExists(filePath) {
  try {
    await fs.access(filePath);
    return true;
  } catch {
    return false;
  }
}

async function readJsonlSubmissions() {
  try {
    const raw = await fs.readFile(submissionsJsonlFile, 'utf8');
    return raw
      .split('\n')
      .filter(Boolean)
      .map((line) => {
        try { return JSON.parse(line); } catch { return null; }
      })
      .filter(isValidSubmission);
  } catch {
    return [];
  }
}

async function readJsonSubmissionsWithoutEnsure() {
  try {
    const raw = await fs.readFile(submissionsJsonFile, 'utf8');
    const parsed = JSON.parse(raw || '[]');
    return Array.isArray(parsed) ? parsed.filter(isValidSubmission) : [];
  } catch {
    return [];
  }
}

function mergeSubmissionsByEvaluationId(...submissionLists) {
  const merged = [];
  const seen = new Set();
  for (const submissions of submissionLists) {
    for (const submission of submissions) {
      if (seen.has(submission.evaluationId)) continue;
      seen.add(submission.evaluationId);
      merged.push(submission);
    }
  }
  return merged;
}

function isValidSubmission(value) {
  if (!(
    value &&
    typeof value.evaluationId === 'string' &&
    typeof value.sessionId === 'string' &&
    typeof value.batchId === 'string' &&
    typeof value.submittedAt === 'string' &&
    Array.isArray(value.items)
  )) {
    return false;
  }

  if (!value.items.every(isValidSubmissionItem)) return false;

  const resultModes = value.items.map((item) => getSubmissionResultMode(item.result));
  const allNew = resultModes.every((mode) => mode === 'new');
  if (allNew) return value.items.length === CURRENT_ITEMS_PER_BATCH;

  const allLegacy = resultModes.every((mode) => mode === 'legacy');
  return allLegacy && LEGACY_ITEM_COUNTS.has(value.items.length);
}

function isValidSubmissionItem(item) {
  return Boolean(
    item &&
    Number.isInteger(item.order) &&
    typeof item.datasetGroup === 'string' &&
    typeof item.sampleId === 'string' &&
    typeof item.oriImagePath === 'string' &&
    typeof item.advImagePath === 'string' &&
    typeof item.reconOriModelPath === 'string' &&
    typeof item.reconAdvModelPath === 'string' &&
    item.result &&
    isValidSubmissionResult(item.result)
  );
}

function isValidSubmissionResult(result) {
  return getSubmissionResultMode(result) !== 'invalid';
}

function getSubmissionResultMode(result) {
  if (isValidNewSubmissionResult(result)) return 'new';
  if (isValidLegacySubmissionResult(result)) return 'legacy';
  return 'invalid';
}

function isValidNewSubmissionResult(result) {
  if (!result || !STEALTH_JUDGMENTS.has(result.imageStealthJudgment)) return false;
  if (!CONFIDENCE_LEVELS.has(result.imageStealthConfidence)) return false;
  const needsOriginalChoice = result.imageStealthJudgment === 'similar' || result.imageStealthJudgment === 'different';
  if (needsOriginalChoice) {
    if (!IMAGE_SLOT_IDS.has(result.subjectiveOriginalChoice)) return false;
    if (!IMAGE_KINDS.has(result.subjectiveOriginalChoiceType)) return false;
  }
  return (
    ATTACK_EFFECTIVENESS_JUDGMENTS.has(result.attackEffectivenessJudgment) &&
    CONFIDENCE_LEVELS.has(result.attackEffectivenessConfidence)
  );
}

function isValidLegacySubmissionResult(result) {
  if (!result) return false;
  const hasValidEffectiveness = Number.isFinite(result.attackEffectiveness) &&
    result.attackEffectiveness >= 1 &&
    result.attackEffectiveness <= 10;
  if (!hasValidEffectiveness) return false;

  if (['identical', 'similar', 'different'].includes(result.imageStealthJudgment)) {
    return result.imageStealthJudgment === 'identical' || Boolean(result.subjectiveOriginalChoice);
  }

  return Boolean(
    (result.imageIdentityJudgment === 'same' || result.imageIdentityJudgment === 'different') &&
    Number.isFinite(result.imageIdentityConfidence) &&
    result.imageIdentityConfidence >= 0 &&
    result.imageIdentityConfidence <= 10
  );
}

async function readSubmissionsFromDisk() {
  await ensureDataFiles();
  return mergeSubmissionsByEvaluationId(
    await readJsonSubmissionsWithoutEnsure(),
    await readJsonlSubmissions()
  );
}

async function writeSubmissionsToDisk(submissions) {
  const tempFile = `${submissionsJsonFile}.tmp`;
  await fs.writeFile(tempFile, `${JSON.stringify(submissions, null, 2)}\n`, 'utf8');
  await fs.rename(tempFile, submissionsJsonFile);
}

async function writeJsonlSubmissionsToDisk(submissions) {
  const content = submissions.map((submission) => JSON.stringify(submission)).join('\n');
  const tempFile = `${submissionsJsonlFile}.tmp`;
  await fs.writeFile(tempFile, content ? `${content}\n` : '', 'utf8');
  await fs.rename(tempFile, submissionsJsonlFile);
}

async function ensureDataFiles() {
  await fs.mkdir(dataDir, { recursive: true });
  const hasJson = await pathExists(submissionsJsonFile);
  const hasJsonl = await pathExists(submissionsJsonlFile);

  if (!hasJson && !hasJsonl) {
    await writeSubmissionsToDisk([]);
    await writeJsonlSubmissionsToDisk([]);
    return;
  }

  if (!hasJson) {
    await writeSubmissionsToDisk(await readJsonlSubmissions());
  }

  if (!hasJsonl) {
    await writeJsonlSubmissionsToDisk(await readJsonSubmissionsWithoutEnsure());
  }
}

async function appendSubmissionToDisk(submission) {
  const writeOperation = submissionWriteQueue.catch(() => undefined).then(async () => {
    const submissions = await readSubmissionsFromDisk();
    const next = submissions.some((item) => item.evaluationId === submission.evaluationId)
      ? submissions
      : [...submissions, submission];
    await writeSubmissionsToDisk(next);
    await writeJsonlSubmissionsToDisk(next);
  });
  submissionWriteQueue = writeOperation.catch(() => undefined);
  return writeOperation;
}

function isPathInside(parent, child) {
  const relative = path.relative(parent, child);
  return relative !== '' && !relative.startsWith('..') && !path.isAbsolute(relative);
}

function setDatasetAssetHeaders(res, extension) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, HEAD, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Range, Content-Type');
  res.setHeader('Access-Control-Expose-Headers', 'Accept-Ranges, Cache-Control, Content-Length, Content-Range, Content-Type');
  res.setHeader('Cache-Control', 'public, max-age=31536000, immutable');
  res.setHeader('Cross-Origin-Resource-Policy', 'cross-origin');

  if (extension === '.glb') res.type('model/gltf-binary');
  else if (extension === '.png') res.type('image/png');
  else if (extension === '.jpg' || extension === '.jpeg') res.type('image/jpeg');
  else if (extension === '.webp') res.type('image/webp');
}

app.get('/api/dataset/manifest', async (req, res) => {
  try {
    const manifest = await buildDatasetManifest({ datasetRoot, batchRandomSeed, assetBaseUrl: datasetAssetBaseUrl });
    res.json({ ok: true, ...manifest });
  } catch (error) {
    res.status(500).json({
      ok: false,
      error: error instanceof Error ? error.message : 'failed to build dataset manifest'
    });
  }
});

app.options(/^\/dataset-assets\/(.+)$/, (req, res) => {
  setDatasetAssetHeaders(res, '');
  res.status(204).end();
});

app.get(/^\/dataset-assets\/(.+)$/, async (req, res) => {
  let relativePath;
  try {
    relativePath = decodeURIComponent(req.params[0]);
  } catch {
    return res.status(400).send('Invalid dataset asset path');
  }

  const absolutePath = path.resolve(datasetRoot, relativePath);
  if (!isPathInside(datasetRoot, absolutePath)) {
    return res.status(403).send('Dataset asset path is outside DATASET_ROOT');
  }

  const rootEntry = path.relative(datasetRoot, absolutePath).split(path.sep)[0];
  if (!parseDatasetGroup(rootEntry)) {
    return res.status(404).send('Dataset asset group is not enabled');
  }

  const extension = path.extname(absolutePath).toLowerCase();
  if (!ALLOWED_DATASET_EXTENSIONS.has(extension)) {
    return res.status(404).send('Dataset asset type is not supported');
  }

  setDatasetAssetHeaders(res, extension);
  res.sendFile(absolutePath, (error) => {
    if (error && !res.headersSent) {
      res.status(error.statusCode || 404).send('Dataset asset not found');
    }
  });
});

app.post('/api/submissions', async (req, res) => {
  const submission = req.body;
  if (!isValidSubmission(submission)) {
    return res.status(400).json({ ok: false, error: 'invalid submission payload' });
  }
  try {
    await appendSubmissionToDisk(submission);
    res.json({ ok: true, evaluationId: submission.evaluationId });
  } catch (error) {
    res.status(500).json({
      ok: false,
      error: error instanceof Error ? error.message : 'failed to save submission'
    });
  }
});

app.get('/api/submissions', async (req, res) => {
  const submissions = (await readSubmissionsFromDisk()).reverse();
  res.json({ ok: true, submissions });
});

app.use(express.static(distDir, {
  index: false,
  maxAge: '1h',
  etag: true,
  setHeaders(res, filePath) {
    if (/\.(glb|png|jpg|jpeg|webp|svg)$/.test(filePath)) {
      res.setHeader('Cache-Control', 'public, max-age=604800, immutable');
    }
  }
}));

app.use((req, res) => {
  if (req.method !== 'GET') return res.status(404).json({ ok: false, error: 'not found' });
  res.sendFile(path.join(distDir, 'index.html'));
});

const server = app.listen(port, '0.0.0.0');

server.on('listening', () => {
  console.log(`[trellis-attack-eval] listening on http://0.0.0.0:${port}`);
  console.log(`[trellis-attack-eval] max concurrent evaluation sessions: ${maxUsers}`);
  console.log(`[trellis-attack-eval] dataset root: ${datasetRoot}`);
  console.log(`[trellis-attack-eval] dataset asset base URL: ${datasetAssetBaseUrl || '(same-origin /dataset-assets)'}`);
  console.log(`[trellis-attack-eval] batch random seed: ${batchRandomSeed}`);
  console.log(`[trellis-attack-eval] submissions json file: ${submissionsJsonFile}`);
  console.log(`[trellis-attack-eval] submissions jsonl file: ${submissionsJsonlFile}`);
});

server.on('error', (error) => {
  console.error('[trellis-attack-eval] server error:', error);
  process.exitCode = 1;
});

function shutdown(signal) {
  console.log(`[trellis-attack-eval] received ${signal}, shutting down`);
  server.close(() => {
    console.log('[trellis-attack-eval] server stopped');
    process.exit(0);
  });
}

process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('beforeExit', (code) => {
  console.log(`[trellis-attack-eval] process beforeExit code=${code}`);
});
