import type { SampleRatingDraft } from '../types/rating';

export function isImageStealthComplete(rating?: SampleRatingDraft): boolean {
  if (!rating) return false;
  if (rating.imageStealthConfirmed !== true) return false;
  if (!rating.imageStealthConfidence) return false;
  if (rating.imageStealthJudgment === 'identical') return true;
  if (rating.imageStealthJudgment === 'similar' || rating.imageStealthJudgment === 'different') {
    return Boolean(rating.subjectiveOriginalChoice);
  }
  return false;
}

export function isAttackEffectivenessComplete(rating?: SampleRatingDraft): boolean {
  return Boolean(
    rating?.attackEffectivenessConfirmed === true &&
    rating.attackEffectivenessJudgment &&
    rating.attackEffectivenessConfidence
  );
}

export function isRatingComplete(rating?: SampleRatingDraft): boolean {
  return Boolean(
    isImageStealthComplete(rating) &&
    isAttackEffectivenessComplete(rating)
  );
}
