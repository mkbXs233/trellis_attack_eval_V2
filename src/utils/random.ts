function seedToNumber(seed: number | string): number {
  if (typeof seed === 'number') return seed;
  let hash = 2166136261;
  for (let index = 0; index < seed.length; index += 1) {
    hash ^= seed.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

export function stableShuffle<T>(items: T[], seed: number | string = 20260703): T[] {
  const result = [...items];
  let value = seedToNumber(seed);
  const random = () => {
    value = (value * 9301 + 49297) % 233280;
    return value / 233280;
  };
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.floor(random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

function randomFloat(): number {
  const cryptoObject = globalThis.crypto;
  if (cryptoObject?.getRandomValues) {
    const value = new Uint32Array(1);
    cryptoObject.getRandomValues(value);
    return value[0] / 0x100000000;
  }
  return Math.random();
}

export function shuffleRandom<T>(items: T[]): T[] {
  const result = [...items];
  for (let i = result.length - 1; i > 0; i -= 1) {
    const j = Math.floor(randomFloat() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

export function pickRandomIndex(length: number, avoidIndex?: number): number {
  if (length <= 1) return 0;
  let index = Math.floor(randomFloat() * length);
  if (avoidIndex !== undefined && index === avoidIndex) {
    index = (index + 1 + Math.floor(randomFloat() * (length - 1))) % length;
  }
  return index;
}

export function uid(prefix: string): string {
  const rand = Math.floor(randomFloat() * 0xffffffff).toString(36).padStart(7, '0');
  return `${prefix}_${Date.now()}_${rand}`;
}
