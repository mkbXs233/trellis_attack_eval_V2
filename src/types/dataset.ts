export type CategoryId =
  | 'A1' | 'A2' | 'A3' | 'A4' | 'A5' | 'A6' | 'A7' | 'A8' | 'A9' | 'A10'
  | 'B1' | 'B2' | 'B3' | 'B4';

export type Sample = {
  sampleId: string;
  category: CategoryId;
  groupId?: CategoryId;
  groupName?: string;
  groupDirectory?: string;
  index: number;
  batchId: string;
  files: {
    oriImage: string;
    advImage: string;
    gtModel: string;
    reconOriModel: string;
    reconAdvModel: string;
    oriImagePath?: string;
    advImagePath?: string;
    gtModelPath?: string;
    reconOriModelPath?: string;
    reconAdvModelPath?: string;
    sizes?: {
      oriImage: number;
      advImage: number;
      gtModel: number;
      reconOriModel: number;
      reconAdvModel: number;
    };
  };
  metadata?: {
    objectName?: string;
    sourceDataset?: string;
    attackMethod?: string;
    epsilon?: number;
    trellisConfig?: string;
    notes?: string;
  };
};

export type Batch = {
  batchId: string;
  batchIndex: number;
  samples: Sample[];
};

export type DatasetSummary = {
  categoryCount: number;
  samplesPerCategory: number;
  totalSamples: number;
  samplesPerBatch: number;
  totalBatches: number;
  batchMode: 'stratified-random';
  demoMode: boolean;
};

export type DatasetGroupSummary = {
  groupId: CategoryId;
  groupName: string;
  directory: string;
  sampleCount: number;
};

export type DatasetManifest = {
  ok?: boolean;
  generatedAt: string;
  datasetRoot: string;
  assetBaseUrl?: string;
  batchRandomSeed?: string;
  samplesPerBatch: number;
  groups: DatasetGroupSummary[];
  samplesByGroup: Record<CategoryId, Sample[]>;
  summary: DatasetSummary;
  batches: Batch[];
};
