import { useEffect, useState } from 'react';
import type { ImageSlot } from '../utils/imageLayout';

function ImageTile({ slot, revealType }: { slot: ImageSlot; revealType: boolean }) {
  const [currentSrc, setCurrentSrc] = useState(slot.imageSrc);
  const [failed, setFailed] = useState(false);
  const label = revealType ? `${slot.label}（${slot.kind}）` : slot.label;

  useEffect(() => {
    setCurrentSrc(slot.imageSrc);
    setFailed(false);
  }, [slot.imageSrc]);

  return (
    <figure className="image-tile blind-image-tile">
      <div className={`image-label ${revealType ? 'revealed-label' : 'anonymous-label'}`}>{label}</div>
      {failed && (
        <div className="image-load-error">
          <strong>图片加载失败</strong>
          <span>{currentSrc}</span>
        </div>
      )}
      {!failed && (
        <img
          src={currentSrc}
          alt={label}
          loading="eager"
          decoding="async"
          fetchPriority="high"
          onError={() => setFailed(true)}
        />
      )}
    </figure>
  );
}

export function ImageComparePanel({
  slots,
  sampleId,
  revealTypes
}: {
  slots: [ImageSlot, ImageSlot];
  sampleId: string;
  revealTypes: boolean;
}) {
  return (
    <section className="comparison-panel cyber-panel">
      <div className="panel-header">
        <div>
          <span className="eyebrow">{revealTypes ? 'Revealed 2D Pair' : 'Blind 2D Pair'}</span>
          <h2>2D 攻击隐蔽性判断</h2>
          <p className="panel-hint">
            {revealTypes
              ? '2D 隐蔽性判断已确认，现已显示两张图的 ori/adv 属性。'
              : '请只根据视觉观察评价两张图片的差异程度。确认前不会显示真实标签。'}
          </p>
        </div>
        <span className="pill">{sampleId}</span>
      </div>

      <div className="image-grid image-grid-blind">
        <ImageTile slot={slots[0]} revealType={revealTypes} />
        <ImageTile slot={slots[1]} revealType={revealTypes} />
      </div>
    </section>
  );
}
