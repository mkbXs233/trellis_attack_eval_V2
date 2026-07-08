import type { Sample } from '../types/dataset';
import type { ImageKind, ImageSlotId } from '../types/rating';

export type ImageSlot = {
  slot: ImageSlotId;
  label: '图像 A' | '图像 B';
  kind: ImageKind;
  imageSrc: string;
  reconstructionSrc: string;
  reconstructionSizeBytes?: number;
};

function hashString(value: string): number {
  let hash = 2166136261;
  for (let index = 0; index < value.length; index += 1) {
    hash ^= value.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

export function getImageLayout(sample: Sample): [ImageSlot, ImageSlot] {
  const oriSlot: ImageSlot = {
    slot: 'imageA',
    label: '图像 A',
    kind: 'ori',
    imageSrc: sample.files.oriImage,
    reconstructionSrc: sample.files.reconOriModel,
    reconstructionSizeBytes: sample.files.sizes?.reconOriModel
  };
  const advSlot: ImageSlot = {
    slot: 'imageB',
    label: '图像 B',
    kind: 'adv',
    imageSrc: sample.files.advImage,
    reconstructionSrc: sample.files.reconAdvModel,
    reconstructionSizeBytes: sample.files.sizes?.reconAdvModel
  };

  if (hashString(sample.sampleId) % 2 === 0) {
    return [oriSlot, advSlot];
  }

  return [
    { ...advSlot, slot: 'imageA', label: '图像 A' },
    { ...oriSlot, slot: 'imageB', label: '图像 B' }
  ];
}

export function resolveChoiceKind(slots: [ImageSlot, ImageSlot], slotId?: ImageSlotId): ImageKind | undefined {
  return slots.find((slot) => slot.slot === slotId)?.kind;
}
