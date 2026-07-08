import type { Batch } from '../types/dataset';
import type { SampleRatingDraft } from '../types/rating';
import { isRatingComplete } from '../utils/rating';

type Props = {
  batch: Batch;
  draft: Record<string, SampleRatingDraft>;
  onSelect: (index: number) => void;
  currentIndex: number;
  maxUnlockedIndex: number;
};

export function BatchSummary({ batch, draft, onSelect, currentIndex, maxUnlockedIndex }: Props) {
  return (
    <aside className="batch-summary cyber-panel">
      <div className="panel-header compact">
        <div>
          <span className="eyebrow">Batch Samples</span>
          <h3>{batch.batchId}</h3>
        </div>
      </div>
      <div className="sample-nav-list">
        {batch.samples.map((sample, index) => {
          const complete = isRatingComplete(draft[sample.sampleId]);
          const locked = index > maxUnlockedIndex;
          return (
            <button
              type="button"
              key={sample.sampleId}
              className={`sample-nav-item ${index === currentIndex ? 'active' : ''} ${complete ? 'done' : ''} ${locked ? 'locked' : ''}`}
              onClick={() => onSelect(index)}
              disabled={locked}
              title={locked ? '请先完成前一个未完成样本' : undefined}
            >
              <span>{index + 1}</span>
              <strong>{sample.sampleId}</strong>
              <em>{locked ? '待解锁' : complete ? '已完成' : '未完成'}</em>
            </button>
          );
        })}
      </div>
    </aside>
  );
}
