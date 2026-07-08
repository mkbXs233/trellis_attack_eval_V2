import { ImageComparePanel } from './ImageComparePanel';
import { ModelViewer } from './ModelViewer';
import { RatingPanel } from './RatingPanel';
import type { Sample } from '../types/dataset';
import type { SampleRatingDraft } from '../types/rating';
import { getImageLayout } from '../utils/imageLayout';
import { isImageStealthComplete } from '../utils/rating';

type Props = {
  sample: Sample;
  rating: SampleRatingDraft;
  onRatingChange: (rating: SampleRatingDraft) => void;
};

export function SampleCard({ sample, rating, onRatingChange }: Props) {
  const imageSlots = getImageLayout(sample);
  const revealImageTypes = isImageStealthComplete(rating);

  const modelReviewSection = (
    <section className="models-section cyber-panel">
      <div className="panel-header">
        <div>
          <span className="eyebrow">Interactive GLB Preview</span>
          <h2>3D 资产与重建结果</h2>
          <p className="panel-hint">三个窗口均支持旋转、缩放和独立重置视角。图像 A/B 与上方 2D 图像保持一致，并标明 ori/adv 属性。</p>
        </div>
        <span className="pill">GLB · rotate / zoom</span>
      </div>
      <div className="model-grid">
        <ModelViewer title="原始参考资产" src={sample.files.gtModel} sizeBytes={sample.files.sizes?.gtModel} />
        <ModelViewer title={`${imageSlots[0].label}（${imageSlots[0].kind}）对应 3D 重建结果`} src={imageSlots[0].reconstructionSrc} sizeBytes={imageSlots[0].reconstructionSizeBytes} />
        <ModelViewer title={`${imageSlots[1].label}（${imageSlots[1].kind}）对应 3D 重建结果`} src={imageSlots[1].reconstructionSrc} sizeBytes={imageSlots[1].reconstructionSizeBytes} />
      </div>
    </section>
  );

  return (
    <div className="sample-card cyber-panel sample-card-upgraded">
      <div className="sample-meta-row">
        <div>
          <span className="eyebrow">Current Sample</span>
          <h1>{sample.sampleId}</h1>
        </div>
        <div className="meta-chips">
          <span>{sample.category}</span>
          {sample.groupDirectory && <span>{sample.groupDirectory}</span>}
          <span>index {sample.index.toString().padStart(4, '0')}</span>
          <span>{sample.batchId}</span>
        </div>
      </div>

      <ImageComparePanel slots={imageSlots} sampleId={sample.sampleId} revealTypes={revealImageTypes} />

      <RatingPanel
        rating={rating}
        imageSlots={imageSlots}
        modelReviewSection={modelReviewSection}
        onChange={onRatingChange}
      />
    </div>
  );
}
