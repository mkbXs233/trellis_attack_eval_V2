import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Cloud, Play, RefreshCcw, Save, Send } from 'lucide-react';
import { getBatch, getRandomBatch } from './api/datasetApi';
import { getLocalSubmissions, submitBatchSubmission, syncLocalSubmissionsToRemote } from './api/ratingApi';
import { heartbeatRemoteSession, joinRemoteSession, leaveRemoteSession, type RemoteSessionState } from './api/serverApi';
import { ProgressBar } from './components/ProgressBar';
import { BatchSummary } from './components/BatchSummary';
import { SampleCard } from './components/SampleCard';
import type { Batch } from './types/dataset';
import type { BatchSubmission, SampleRatingDraft } from './types/rating';
import { clearDraft, getBatchStartedAt, getSessionId, readDraft, rotateSessionId, saveDraft } from './utils/storage';
import { uid } from './utils/random';
import { getImageLayout, resolveChoiceKind } from './utils/imageLayout';
import { isRatingComplete } from './utils/rating';
import { startBatchAssetPreload } from './utils/batchPreload';
import './styles/globals.css';

type View = 'home' | 'evaluation' | 'results';

function getInitialView(): View {
  const hash = window.location.hash.replace('#', '');
  if (hash.startsWith('/results')) return 'results';
  if (hash.startsWith('/batch/')) return 'evaluation';
  return 'home';
}

function getBatchIdFromHash(): string | undefined {
  const match = window.location.hash.match(/#\/batch\/((?:batch_\d{3})|(?:draw_\d+))/);
  return match?.[1];
}

function routeHash(view: View, batchId?: string): string {
  if (view === 'evaluation' && batchId) return `/batch/${batchId}`;
  if (view === 'results') return '/results';
  return '/';
}

export default function App() {
  const [sessionId, setSessionId] = useState(() => getSessionId());
  const [view, setView] = useState<View>(getInitialView);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [draft, setDraft] = useState<Record<string, SampleRatingDraft>>({});
  const [submissions, setSubmissions] = useState<BatchSubmission[]>([]);
  const [status, setStatus] = useState<string>('');
  const [serverState, setServerState] = useState<RemoteSessionState>({ ok: true, remoteAvailable: false });
  const preloadTaskRef = useRef<{ abort: () => void; reprioritize: (index: number) => void } | null>(null);

  useEffect(() => {
    let cancelled = false;

    async function loadSubmissions() {
      const initial = await getLocalSubmissions();
      if (!cancelled) setSubmissions(initial);

      const syncResult = await syncLocalSubmissionsToRemote();
      if (!cancelled && syncResult.submitted > 0) {
        setSubmissions(await getLocalSubmissions());
      }
    }

    void loadSubmissions();

    joinRemoteSession(sessionId).then(setServerState);
    const interval = window.setInterval(() => heartbeatRemoteSession(sessionId), 60000);
    const leave = () => leaveRemoteSession(sessionId);
    window.addEventListener('beforeunload', leave);

    const batchId = getBatchIdFromHash();
    if (batchId) {
      getBatch(batchId)
        .then((found) => {
          if (found) loadBatch(found, false);
          else setStatus(`未找到批次 ${batchId}。请确认真实数据集 manifest 已加载。`);
        })
        .catch((error) => setStatus(error instanceof Error ? error.message : '真实数据集加载失败。'));
    }

    return () => {
      cancelled = true;
      preloadTaskRef.current?.abort();
      preloadTaskRef.current = null;
      window.clearInterval(interval);
      window.removeEventListener('beforeunload', leave);
      leave();
    };
  }, [sessionId]);

  useEffect(() => {
    if (view !== 'evaluation' || !batch) return;
    preloadTaskRef.current?.reprioritize(currentIndex);
  }, [batch, currentIndex, view]);

  const completedCount = useMemo(() => {
    if (!batch) return 0;
    return batch.samples.filter((sample) => isRatingComplete(draft[sample.sampleId])).length;
  }, [batch, draft]);

  const firstIncompleteIndex = useMemo(() => {
    if (!batch) return -1;
    return batch.samples.findIndex((sample) => !isRatingComplete(draft[sample.sampleId]));
  }, [batch, draft]);

  const currentSample = batch?.samples[currentIndex];
  const currentSampleComplete = currentSample ? isRatingComplete(draft[currentSample.sampleId]) : false;
  const currentSessionCompletedBatchIds = useMemo(() => new Set(
    submissions
      .filter((submission) => submission.sessionId === sessionId)
      .map((submission) => submission.batchId)
  ), [sessionId, submissions]);
  const maxUnlockedSampleIndex = batch
    ? (firstIncompleteIndex === -1 ? batch.samples.length - 1 : firstIncompleteIndex)
    : -1;
  const isServerFull = serverState.remoteAvailable && !serverState.ok;

  function abortBatchPreload() {
    preloadTaskRef.current?.abort();
    preloadTaskRef.current = null;
  }

  function setRoute(nextView: View, batchId?: string) {
    setView(nextView);
    const nextHash = routeHash(nextView, batchId);
    if (window.location.hash !== `#${nextHash}`) window.location.hash = nextHash;
  }

  function goHome() {
    if (view === 'evaluation') abortBatchPreload();
    setRoute('home');
  }

  function goBack() {
    if (view === 'evaluation') {
      abortBatchPreload();
      setRoute('home');
      return;
    }
    if (view === 'results' && batch) {
      setRoute('evaluation', batch.batchId);
      return;
    }
    setRoute('home');
  }

  function loadBatch(nextBatch: Batch, pushRoute = true) {
    abortBatchPreload();
    setBatch(nextBatch);
    setCurrentIndex(0);
    setDraft(readDraft(nextBatch.batchId));
    getBatchStartedAt(nextBatch.batchId);
    preloadTaskRef.current = startBatchAssetPreload(nextBatch, { startIndex: 0 });
    if (pushRoute) setRoute('evaluation', nextBatch.batchId);
    else setView('evaluation');
  }

  async function startRandomBatch() {
    if (isServerFull) {
      setStatus('当前在线评测人数已达到 99 人上限，请稍后再进入。');
      return;
    }
    try {
      const randomBatch = await getRandomBatch(currentSessionCompletedBatchIds);
      loadBatch(randomBatch);
    } catch (error) {
      setStatus(error instanceof Error ? error.message : '真实数据集加载失败。请确认 DATASET_ROOT 和服务端状态。');
    }
  }

  function updateRating(sampleId: string, rating: SampleRatingDraft) {
    if (!batch) return;
    const next = { ...draft, [sampleId]: rating };
    setDraft(next);
    saveDraft(batch.batchId, next);
    setStatus('评分已暂存。');
  }

  function goToSample(index: number) {
    if (!batch) return;
    if (index < 0 || index >= batch.samples.length) return;
    if (index > maxUnlockedSampleIndex) {
      setStatus(`请先完成第 ${maxUnlockedSampleIndex + 1} 个样本，才能进入后续样本。`);
      return;
    }
    setCurrentIndex(index);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function goNext() {
    if (!currentSample) return;
    if (!currentSampleComplete) {
      setStatus('当前样本尚未完成图像判断、置信度和攻击有效性判断，不能进入下一个样本。');
      return;
    }
    goToSample(Math.min(currentIndex + 1, (batch?.samples.length || 1) - 1));
  }

  async function submitBatch() {
    if (!batch) return;
    const missing = batch.samples.filter((sample) => !isRatingComplete(draft[sample.sampleId]));
    if (missing.length > 0) {
      setStatus(`仍有 ${missing.length} 个样本未完成评测。`);
      return;
    }

    const confirmed = window.confirm('确认提交当前批次的全部评分？提交后会清除当前批次暂存草稿。');
    if (!confirmed) return;

    const startedAt = getBatchStartedAt(batch.batchId);
    const submittedAt = new Date().toISOString();

    const items = batch.samples.map((sample, index) => {
      const item = draft[sample.sampleId];
      const imageSlots = getImageLayout(sample);
      const needsOriginalChoice = item.imageStealthJudgment === 'similar' || item.imageStealthJudgment === 'different';
      const subjectiveOriginalChoice = needsOriginalChoice ? item.subjectiveOriginalChoice : undefined;
      const subjectiveOriginalChoiceType = resolveChoiceKind(imageSlots, subjectiveOriginalChoice);
      return {
        order: index + 1,
        datasetGroup: sample.groupId || sample.category,
        sampleId: sample.sampleId,
        imageAType: imageSlots[0].kind,
        imageBType: imageSlots[1].kind,
        oriImagePath: sample.files.oriImagePath || sample.files.oriImage,
        advImagePath: sample.files.advImagePath || sample.files.advImage,
        gtModelPath: sample.files.gtModelPath || sample.files.gtModel,
        reconOriModelPath: sample.files.reconOriModelPath || sample.files.reconOriModel,
        reconAdvModelPath: sample.files.reconAdvModelPath || sample.files.reconAdvModel,
        result: {
          imageStealthJudgment: item.imageStealthJudgment!,
          imageStealthConfidence: item.imageStealthConfidence!,
          subjectiveOriginalChoice: subjectiveOriginalChoice || null,
          subjectiveOriginalChoiceType: subjectiveOriginalChoiceType || null,
          attackEffectivenessJudgment: item.attackEffectivenessJudgment!,
          attackEffectivenessConfidence: item.attackEffectivenessConfidence!,
          comment: item.comment || ''
        }
      };
    });

    const submission: BatchSubmission = {
      evaluationId: uid('eval'),
      sessionId,
      batchId: batch.batchId,
      items,
      completedCount: items.length,
      totalCount: batch.samples.length,
      startedAt,
      submittedAt,
      userAgent: navigator.userAgent
    };

    const result = await submitBatchSubmission(submission);
    clearDraft(batch.batchId);
    abortBatchPreload();
    setBatch(null);
    setCurrentIndex(0);
    setDraft({});
    const updated = await getLocalSubmissions();
    setSubmissions(updated.some((item) => item.evaluationId === submission.evaluationId)
      ? updated
      : [submission, ...updated]);
    setStatus(result.ok
      ? `提交成功。保存模式：${result.mode === 'server' ? '中国大陆自部署服务器 + 本地备份' : '本地浏览器备份'}。可开始下一批次评测。`
      : `本地已暂存，但服务器写入失败：${result.error}。系统会在网络恢复后自动补写，可开始下一批次评测。`);
    setSessionId(rotateSessionId());
    setRoute('home');
  }

  if (view === 'results') {
    return (
      <main className="app-shell">
        <TopBar view={view} onHome={goHome} onBack={goBack} serverState={serverState} />
        <section className="hero compact-hero result-hero cyber-panel">
          <span className="eyebrow">Results</span>
          <h1>评分结果</h1>
          <p>当前页面优先显示服务器端汇总提交记录；离线静态模式下显示本机浏览器备份。</p>
          <div className="hero-actions">
            <button type="button" className="secondary-button" onClick={goBack}>
              <ArrowLeft size={18} /> 返回上一级
            </button>
          </div>
        </section>
        <ResultsTable submissions={submissions} />
        {status && <div className="toast">{status}</div>}
      </main>
    );
  }

  if (view === 'evaluation' && batch && currentSample) {
    return (
      <main className="app-shell evaluation-shell">
        <TopBar view={view} onHome={goHome} onBack={goBack} serverState={serverState} />
        <section className="evaluation-header cyber-panel">
          <div>
            <span className="eyebrow">Evaluation Batch</span>
            <h1>{batch.batchId}</h1>
            <p>当前样本：第 {currentIndex + 1} / {batch.samples.length} 个。请先确认 2D 攻击隐蔽性判断与置信度，再查看 3D 重建并确认攻击有效性判断与置信度；主观结果确认后不能修改。</p>
            <button type="button" className="secondary-button inline-back-button" onClick={goBack}>
              <ArrowLeft size={18} /> 返回上一级
            </button>
          </div>
          <div className="header-progress-card">
            <ProgressBar completed={completedCount} total={batch.samples.length} label="当前批次完成度" />
          </div>
        </section>

          <div className="evaluation-layout">
          <BatchSummary
            batch={batch}
            draft={draft}
            currentIndex={currentIndex}
            maxUnlockedIndex={maxUnlockedSampleIndex}
            onSelect={goToSample}
          />
          <div className="main-evaluation-column">
            <SampleCard
              sample={currentSample}
              rating={draft[currentSample.sampleId] || {}}
              onRatingChange={(rating) => updateRating(currentSample.sampleId, rating)}
            />

            <div className="sticky-actions cyber-panel">
              <button type="button" className="secondary-button" onClick={() => goToSample(currentIndex - 1)} disabled={currentIndex === 0}>
                <ArrowLeft size={18} /> 上一个样本
              </button>
              <button type="button" className="secondary-button" onClick={() => { saveDraft(batch.batchId, draft); setStatus('当前批次已暂存。'); }}>
                <Save size={18} /> 暂存
              </button>
              <button
                type="button"
                className="primary-button"
                onClick={goNext}
                disabled={currentIndex === batch.samples.length - 1 || !currentSampleComplete}
                title={!currentSampleComplete ? '完成并确认当前样本后才能进入下一个样本' : undefined}
              >
                下一个样本 <ArrowRight size={18} />
              </button>
              <button type="button" className="submit-button" onClick={submitBatch} disabled={completedCount !== batch.samples.length}>
                <Send size={18} /> 提交批次
              </button>
            </div>
          </div>
        </div>
        {status && <div className="toast">{status}</div>}
      </main>
    );
  }

  return (
    <main className="app-shell home-shell">
      <TopBar view={view} onHome={goHome} onBack={goBack} serverState={serverState} />
      <section className="hero home-hero cyber-panel">
        <div className="hero-copy">
          <span className="eyebrow">Trellis · Single Image 3D Reconstruction</span>
          <h1>对抗攻击效果在线评测平台</h1>
          <p>
            本平台用于主观评估真实数据集中的对抗样本对 Trellis 单图 3D 重建流程的影响。评测者先盲评两张输入图的攻击隐蔽性；确认后查看真实 ori/adv 属性，并在线预览对应 GLB 重建结果。
          </p>
          <div className="dimension-strip">
            <div>
              <strong>维度 Ⅰ</strong>
              <span>2D 攻击隐蔽性三档判断 / 主观原图判断 / 置信度</span>
            </div>
            <div>
              <strong>维度 Ⅱ</strong>
              <span>在线 GLB 预览 / 攻击有效性三档判断 / 置信度</span>
            </div>
          </div>
          {isServerFull && (
            <div className="capacity-warning">当前服务器在线评测人数已达到 99 人上限。请稍后再进入。</div>
          )}
          <div className="capacity-note">
            在线容量：{serverState.remoteAvailable
              ? `${serverState.activeUsers ?? 0}/${serverState.maxUsers ?? 99} 人正在评测`
              : '本地/静态模式，连接服务器后显示实时容量'}
          </div>
          <div className="hero-actions">
            <button type="button" className="primary-button mega-button" onClick={startRandomBatch} disabled={isServerFull}>
              <Play size={19} /> 从 14 类中分层随机抽取样本开始评测
            </button>
          </div>
        </div>
      </section>
      {status && <div className="toast">{status}</div>}
    </main>
  );
}

function TopBar({ view, onHome, onBack, serverState }: { view: View; onHome: () => void; onBack: () => void; serverState: RemoteSessionState }) {
  return (
    <nav className="topbar">
      <button type="button" className="brand" onClick={onHome}>
        <span className="brand-mark">T</span>
        <span>Trellis Attack Eval</span>
      </button>
      <div className="topbar-actions">
        {view !== 'home' && (
          <button type="button" onClick={onBack}><ArrowLeft size={16} /> 返回</button>
        )}
        <span className={`cloud-mode ${serverState.remoteAvailable ? 'online' : 'offline'}`}>
          <Cloud size={16} />
          {serverState.remoteAvailable
            ? `${serverState.activeUsers ?? 0}/${serverState.maxUsers ?? 99} 在线`
            : '本地/静态模式'}
        </span>
      </div>
    </nav>
  );
}

function formatStealthJudgment(result: { imageStealthJudgment?: string; imageIdentityJudgment?: string }): string {
  if (result.imageStealthJudgment === 'identical') return '完全一致';
  if (result.imageStealthJudgment === 'similar') return '大体相近';
  if (result.imageStealthJudgment === 'different') return '区别显著';
  if (result.imageIdentityJudgment === 'same') return '旧记录：是';
  if (result.imageIdentityJudgment === 'different') return '旧记录：否';
  return '-';
}

function formatConfidenceLevel(value?: string): string {
  if (value === 'very_confident') return '十分笃定';
  if (value === 'fairly_confident') return '比较确定';
  if (value === 'uncertain') return '不太确定';
  return '-';
}

function formatAttackEffectiveness(result: { attackEffectivenessJudgment?: string; attackEffectiveness?: number }): string {
  if (result.attackEffectivenessJudgment === 'completely_different') return '完全不同';
  if (result.attackEffectivenessJudgment === 'somewhat_different') return '比较不同';
  if (result.attackEffectivenessJudgment === 'no_obvious_difference') return '无明显差异';
  if (typeof result.attackEffectiveness === 'number') return `旧记录：${result.attackEffectiveness}`;
  return '-';
}

function ResultsTable({ submissions }: { submissions: BatchSubmission[] }) {
  if (submissions.length === 0) {
    return (
      <section className="empty-results cyber-panel">
        <RefreshCcw size={36} />
        <h2>暂无提交结果</h2>
        <p>完成任意一个批次评测后，结果会显示在这里。</p>
      </section>
    );
  }

  const rows = submissions.flatMap((submission) => (submission.items ?? []).map((item) => ({ submission, item })));

  return (
    <section className="results-card cyber-panel">
      <div className="panel-header">
        <div>
          <span className="eyebrow">Submission Records</span>
          <h2>{submissions.length} 次测评提交 · {rows.length} 条样本结果</h2>
        </div>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Evaluation</th>
              <th>Batch</th>
              <th>Order</th>
              <th>Group</th>
              <th>Sample</th>
              <th>Ori Path</th>
              <th>Adv Path</th>
              <th>GT GLB</th>
              <th>Clean GLB</th>
              <th>Adv GLB</th>
              <th>Stealth Judgment</th>
              <th>Stealth Confidence</th>
              <th>Chosen Original</th>
              <th>Attack Effectiveness</th>
              <th>Attack Confidence</th>
              <th>Submitted</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ submission, item }) => (
              <tr key={`${submission.evaluationId}-${item.order}-${item.sampleId}`}>
                <td>{submission.evaluationId}</td>
                <td>{submission.batchId}</td>
                <td>{item.order}</td>
                <td>{item.datasetGroup}</td>
                <td>{item.sampleId}</td>
                <td>{item.oriImagePath || '-'}</td>
                <td>{item.advImagePath || '-'}</td>
                <td>{item.gtModelPath || '-'}</td>
                <td>{item.reconOriModelPath || '-'}</td>
                <td>{item.reconAdvModelPath || '-'}</td>
                <td>{formatStealthJudgment(item.result)}</td>
                <td>{formatConfidenceLevel(item.result.imageStealthConfidence)}</td>
                <td>{item.result.subjectiveOriginalChoice ? `${item.result.subjectiveOriginalChoice} (${item.result.subjectiveOriginalChoiceType})` : '-'}</td>
                <td>{formatAttackEffectiveness(item.result)}</td>
                <td>{formatConfidenceLevel(item.result.attackEffectivenessConfidence)}</td>
                <td>{new Date(submission.submittedAt).toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
