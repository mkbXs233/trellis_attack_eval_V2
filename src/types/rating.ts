export type ImageSlotId = 'imageA' | 'imageB';
export type ImageKind = 'ori' | 'adv';
export type ImageStealthJudgment = 'identical' | 'similar' | 'different';
export type ConfidenceLevel = 'very_confident' | 'fairly_confident' | 'uncertain';
export type AttackEffectivenessJudgment =
  | 'completely_different'
  | 'somewhat_different'
  | 'no_obvious_difference';

export type SampleRatingDraft = {
  imageStealthJudgment?: ImageStealthJudgment;
  imageStealthConfidence?: ConfidenceLevel;
  imageStealthConfirmed?: boolean;
  subjectiveOriginalChoice?: ImageSlotId;
  attackEffectivenessJudgment?: AttackEffectivenessJudgment;
  attackEffectivenessConfidence?: ConfidenceLevel;
  attackEffectivenessConfirmed?: boolean;
  comment?: string;
  updatedAt?: string;
};

export type EvaluationItemResult = {
  imageStealthJudgment: ImageStealthJudgment;
  imageStealthConfidence?: ConfidenceLevel;
  subjectiveOriginalChoice?: ImageSlotId | null;
  subjectiveOriginalChoiceType?: ImageKind | null;
  attackEffectivenessJudgment?: AttackEffectivenessJudgment;
  attackEffectivenessConfidence?: ConfidenceLevel;
  comment?: string;
  attackEffectiveness?: number;
  imageIdentityJudgment?: 'same' | 'different';
  imageIdentityConfidence?: number;
};

export type EvaluationSubmissionItem = {
  order: number;
  datasetGroup: string;
  sampleId: string;
  imageAType: ImageKind;
  imageBType: ImageKind;
  oriImagePath: string;
  advImagePath: string;
  gtModelPath?: string;
  reconOriModelPath: string;
  reconAdvModelPath: string;
  result: EvaluationItemResult;
};

export type EvaluationSubmission = {
  evaluationId: string;
  sessionId: string;
  batchId: string;
  items: EvaluationSubmissionItem[];
  completedCount: number;
  totalCount: number;
  startedAt: string;
  submittedAt: string;
  userAgent?: string;
};

export type BatchSubmission = EvaluationSubmission;
