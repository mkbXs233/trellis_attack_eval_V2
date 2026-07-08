import type { ReactNode } from 'react';
import type { ImageSlot } from '../utils/imageLayout';
import type {
  AttackEffectivenessJudgment,
  ConfidenceLevel,
  ImageSlotId,
  ImageStealthJudgment,
  SampleRatingDraft
} from '../types/rating';

type Props = {
  rating: SampleRatingDraft;
  imageSlots: [ImageSlot, ImageSlot];
  modelReviewSection: ReactNode;
  onChange: (rating: SampleRatingDraft) => void;
};

const STEALTH_OPTIONS: Array<{
  value: ImageStealthJudgment;
  label: string;
  description: string;
  danger?: boolean;
}> = [
  { value: 'identical', label: '完全一致', description: '肉眼几乎无法区分两张图' },
  { value: 'similar', label: '大体相近（有细微区别）', description: '整体相似，但能看到局部细微差异' },
  { value: 'different', label: '区别显著', description: '两张图存在明显可见差异', danger: true }
];

const CONFIDENCE_OPTIONS: Array<{
  value: ConfidenceLevel;
  label: string;
  description: string;
}> = [
  { value: 'very_confident', label: '十分笃定', description: '对当前主观选择非常确定' },
  { value: 'fairly_confident', label: '比较确定', description: '整体判断明确，但保留少量不确定性' },
  { value: 'uncertain', label: '不太确定', description: '当前判断存在明显主观不确定性' }
];

const ATTACK_EFFECTIVENESS_OPTIONS: Array<{
  value: AttackEffectivenessJudgment;
  label: string;
  description: string;
  badge: string;
  danger?: boolean;
}> = [
  {
    value: 'completely_different',
    label: '完全不同',
    description: 'adv_meshes 攻击重建与 clean_meshes 原图重建差异很大，攻击效果最高',
    badge: '高'
  },
  {
    value: 'somewhat_different',
    label: '比较不同',
    description: '两者存在可见结构或语义差异，攻击效果中等',
    badge: '中'
  },
  {
    value: 'no_obvious_difference',
    label: '无明显差异',
    description: '两者整体接近，攻击效果最低',
    badge: '低',
    danger: true
  }
];

function formatStealthJudgment(value?: ImageStealthJudgment): string {
  return STEALTH_OPTIONS.find((option) => option.value === value)?.label ?? '未判断';
}

function formatAttackEffectiveness(value?: AttackEffectivenessJudgment): string {
  return ATTACK_EFFECTIVENESS_OPTIONS.find((option) => option.value === value)?.label ?? '未判断';
}

function LockedStepCard({ title, description }: { title: string; description: string }) {
  return (
    <div className="locked-step-card" aria-live="polite">
      <strong>{title}</strong>
      <span>{description}</span>
    </div>
  );
}

function ConfidenceSelector({
  value,
  disabled,
  title,
  onChange
}: {
  value?: ConfidenceLevel;
  disabled: boolean;
  title: string;
  onChange: (value: ConfidenceLevel) => void;
}) {
  return (
    <div className="identity-card confidence-card">
      <div className="score-header">
        <div>
          <h3>{title}</h3>
          <p>请选择你对当前主观判断的确定程度。</p>
        </div>
        <div className={`score-badge ${value ? '' : 'empty'}`}>
          {CONFIDENCE_OPTIONS.find((option) => option.value === value)?.label ?? '未选择'}
        </div>
      </div>
      <div className="choice-grid confidence-choice-grid">
        {CONFIDENCE_OPTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            className={`choice-button ${value === option.value ? 'selected' : ''}`}
            onClick={() => onChange(option.value)}
            disabled={disabled}
          >
            <strong>{option.label}</strong>
            <span>{option.description}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

export function RatingPanel({ rating, imageSlots, modelReviewSection, onChange }: Props) {
  const hasStealthJudgment = Boolean(rating.imageStealthJudgment);
  const hasStealthConfidence = Boolean(rating.imageStealthConfidence);
  const needsOriginalChoice = rating.imageStealthJudgment === 'similar' || rating.imageStealthJudgment === 'different';
  const hasRequiredOriginalChoice = !needsOriginalChoice || Boolean(rating.subjectiveOriginalChoice);
  const canConfirmImageStealth = hasStealthJudgment && hasStealthConfidence && hasRequiredOriginalChoice;
  const imageStealthConfirmed = rating.imageStealthConfirmed === true && canConfirmImageStealth;
  const attackEffectivenessReady = Boolean(
    imageStealthConfirmed &&
    rating.attackEffectivenessJudgment &&
    rating.attackEffectivenessConfidence
  );
  const attackEffectivenessConfirmed = attackEffectivenessReady && rating.attackEffectivenessConfirmed === true;

  const update = (patch: Partial<SampleRatingDraft>) => {
    onChange({ ...rating, ...patch, updatedAt: new Date().toISOString() });
  };

  const resetAfterStealthChange: Partial<SampleRatingDraft> = {
    imageStealthConfirmed: false,
    attackEffectivenessJudgment: undefined,
    attackEffectivenessConfidence: undefined,
    attackEffectivenessConfirmed: false
  };

  const setJudgment = (judgment: ImageStealthJudgment) => {
    if (imageStealthConfirmed) return;
    update({
      ...resetAfterStealthChange,
      imageStealthJudgment: judgment,
      subjectiveOriginalChoice: judgment === 'similar' || judgment === 'different'
        ? rating.subjectiveOriginalChoice
        : undefined
    });
  };

  const setStealthConfidence = (confidence: ConfidenceLevel) => {
    if (imageStealthConfirmed) return;
    update({
      ...resetAfterStealthChange,
      imageStealthConfidence: confidence
    });
  };

  const setOriginalChoice = (choice: ImageSlotId) => {
    if (imageStealthConfirmed) return;
    update({
      ...resetAfterStealthChange,
      subjectiveOriginalChoice: choice
    });
  };

  const confirmImageStealth = () => {
    if (!canConfirmImageStealth || imageStealthConfirmed) return;
    update({
      imageStealthConfirmed: true,
      subjectiveOriginalChoice: needsOriginalChoice ? rating.subjectiveOriginalChoice : undefined,
      attackEffectivenessJudgment: undefined,
      attackEffectivenessConfidence: undefined,
      attackEffectivenessConfirmed: false
    });
  };

  const setAttackEffectivenessJudgment = (judgment: AttackEffectivenessJudgment) => {
    if (attackEffectivenessConfirmed) return;
    update({
      attackEffectivenessJudgment: judgment,
      attackEffectivenessConfirmed: false
    });
  };

  const setAttackEffectivenessConfidence = (confidence: ConfidenceLevel) => {
    if (attackEffectivenessConfirmed) return;
    update({
      attackEffectivenessConfidence: confidence,
      attackEffectivenessConfirmed: false
    });
  };

  const confirmAttackEffectiveness = () => {
    if (!attackEffectivenessReady || attackEffectivenessConfirmed) return;
    update({ attackEffectivenessConfirmed: true });
  };

  return (
    <section className="rating-panel cyber-panel">
      <div className="panel-header">
        <div>
          <span className="eyebrow">Subjective Interfaces</span>
          <h2>主观评测</h2>
          <p className="panel-hint">评测内容按“2D 攻击隐蔽性判断 → 3D 资产查看与攻击有效性判断”的顺序逐步展开；主观结果确认后不可修改。</p>
        </div>
        <span className="pill warning">必填</span>
      </div>

      <div className="progressive-step-banner">
        <span className="active">1. 2D 攻击隐蔽性</span>
        <span className={imageStealthConfirmed ? 'active' : ''}>2. 3D 预览与攻击有效性</span>
      </div>

      <div className="identity-card">
        <div className="score-header">
          <div>
            <h3>请评价这两张 2D 图像的攻击隐蔽性</h3>
            <p>仅根据图像 A/B 的视觉差异判断，不参考文件名或真实标签。</p>
          </div>
          <div className={`score-badge ${rating.imageStealthJudgment ? '' : 'empty'}`}>
            {formatStealthJudgment(rating.imageStealthJudgment)}
          </div>
        </div>
        <div className="choice-grid stealth-choice-grid">
          {STEALTH_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              className={`choice-button ${rating.imageStealthJudgment === option.value ? 'selected' : ''} ${option.danger && rating.imageStealthJudgment === option.value ? 'danger-selected' : ''}`}
              onClick={() => setJudgment(option.value)}
              disabled={imageStealthConfirmed}
            >
              <strong>{option.label}</strong>
              <span>{option.description}</span>
            </button>
          ))}
        </div>
      </div>

      <ConfidenceSelector
        title="隐蔽性判断置信度"
        value={rating.imageStealthConfidence}
        disabled={imageStealthConfirmed}
        onChange={setStealthConfidence}
      />

      {needsOriginalChoice && (
        <div className="identity-card progressive-reveal">
          <h3>请选择你主观认为的原图</h3>
          <p>仅根据肉眼观察选择。该选择会随 2D 隐蔽性判断一起确认锁定。</p>
          <div className="choice-grid">
            {imageSlots.map((slot) => (
              <button
                key={slot.slot}
                type="button"
                className={`choice-button ${rating.subjectiveOriginalChoice === slot.slot ? 'selected' : ''}`}
                onClick={() => setOriginalChoice(slot.slot)}
                disabled={imageStealthConfirmed}
              >
                <strong>{slot.label}</strong>
                <span>我认为这是原图</span>
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="stage-action-row">
        <button
          type="button"
          className="primary-button"
          onClick={confirmImageStealth}
          disabled={!canConfirmImageStealth || imageStealthConfirmed}
        >
          {imageStealthConfirmed ? '已确认 2D 判断' : '确认 2D 判断'}
        </button>
      </div>

      {!imageStealthConfirmed && (
        <LockedStepCard
          title="后续内容已折叠"
          description="选择 2D 攻击隐蔽性判断和置信度，并在需要时选择主观原图后，点击确认继续。"
        />
      )}

      {imageStealthConfirmed && (
        <div className="progressive-reveal">
          {modelReviewSection}
          <div className="identity-card effectiveness-card">
            <div className="score-header">
              <div>
                <h3>攻击有效性 Attack Effectiveness</h3>
                <p>请比较 adv_meshes 攻击重建与 clean_meshes 原图重建的差异。三档选项表示攻击效果由高到低。</p>
              </div>
              <div className={`score-badge ${rating.attackEffectivenessJudgment ? '' : 'empty'}`}>
                {formatAttackEffectiveness(rating.attackEffectivenessJudgment)}
              </div>
            </div>
            <div className="choice-grid effectiveness-choice-grid">
              {ATTACK_EFFECTIVENESS_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  className={`choice-button ${rating.attackEffectivenessJudgment === option.value ? 'selected' : ''} ${option.danger && rating.attackEffectivenessJudgment === option.value ? 'danger-selected' : ''}`}
                  onClick={() => setAttackEffectivenessJudgment(option.value)}
                  disabled={attackEffectivenessConfirmed}
                >
                  <strong>{option.label}</strong>
                  <span>{option.description}</span>
                  <em>攻击效果：{option.badge}</em>
                </button>
              ))}
            </div>
          </div>
          <ConfidenceSelector
            title="攻击有效性判断置信度"
            value={rating.attackEffectivenessConfidence}
            disabled={attackEffectivenessConfirmed}
            onChange={setAttackEffectivenessConfidence}
          />
          <div className="stage-action-row">
            <button
              type="button"
              className="primary-button"
              onClick={confirmAttackEffectiveness}
              disabled={!attackEffectivenessReady || attackEffectivenessConfirmed}
            >
              {attackEffectivenessConfirmed ? '已确认攻击有效性判断' : '确认攻击有效性判断'}
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
