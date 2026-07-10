import type { Batch, Sample } from '../types/dataset';

type PreloadOptions = {
  startIndex?: number;
};

type PreloadTask = {
  abort: () => void;
  reprioritize: (index: number) => void;
};

type PreloadResource = {
  url: string;
  kind: 'image' | 'model';
};

const loadedUrls = new Set<string>();

function orderedSamples(samples: Sample[], startIndex: number): Sample[] {
  if (samples.length === 0) return [];
  const safeIndex = Math.max(0, Math.min(startIndex, samples.length - 1));
  return [...samples.slice(safeIndex), ...samples.slice(0, safeIndex)];
}

function sampleResources(sample: Sample): PreloadResource[] {
  return [
    { url: sample.files.oriImage, kind: 'image' },
    { url: sample.files.advImage, kind: 'image' },
    { url: sample.files.gtModel, kind: 'model' },
    { url: sample.files.reconOriModel, kind: 'model' },
    { url: sample.files.reconAdvModel, kind: 'model' }
  ];
}

function buildQueue(samples: Sample[], startIndex: number, activeUrl?: string): PreloadResource[] {
  const queuedUrls = new Set<string>();
  const resources: PreloadResource[] = [];

  for (const sample of orderedSamples(samples, startIndex)) {
    for (const resource of sampleResources(sample)) {
      if (!resource.url || resource.url === activeUrl) continue;
      if (loadedUrls.has(resource.url) || queuedUrls.has(resource.url)) continue;
      queuedUrls.add(resource.url);
      resources.push(resource);
    }
  }

  return resources;
}

function preloadImage(url: string, signal: AbortSignal): Promise<void> {
  if (signal.aborted) return Promise.reject(new DOMException('Preload aborted', 'AbortError'));

  return new Promise((resolve, reject) => {
    const image = new Image();

    const cleanup = () => {
      image.onload = null;
      image.onerror = null;
      signal.removeEventListener('abort', handleAbort);
    };
    const handleAbort = () => {
      cleanup();
      image.src = '';
      reject(new DOMException('Preload aborted', 'AbortError'));
    };

    image.decoding = 'async';
    image.loading = 'eager';
    image.onload = () => {
      cleanup();
      resolve();
    };
    image.onerror = () => {
      cleanup();
      reject(new Error(`Image preload failed: ${url}`));
    };
    signal.addEventListener('abort', handleAbort, { once: true });
    image.src = url;
  });
}

async function drainResponse(response: Response, signal: AbortSignal): Promise<void> {
  if (!response.body) return;

  const reader = response.body.getReader();
  try {
    while (!signal.aborted) {
      const { done } = await reader.read();
      if (done) return;
    }
    throw new DOMException('Preload aborted', 'AbortError');
  } finally {
    reader.releaseLock();
  }
}

async function preloadModel(url: string, signal: AbortSignal): Promise<void> {
  const response = await fetch(url, {
    cache: 'force-cache',
    credentials: 'same-origin',
    mode: 'cors',
    signal
  });

  if (!response.ok) throw new Error(`GLB preload failed: ${url}`);
  await drainResponse(response, signal);
}

async function preloadResource(resource: PreloadResource, signal: AbortSignal): Promise<void> {
  if (resource.kind === 'image') await preloadImage(resource.url, signal);
  else await preloadModel(resource.url, signal);
  loadedUrls.add(resource.url);
}

export function startBatchAssetPreload(batch: Batch, options: PreloadOptions = {}): PreloadTask {
  const controller = new AbortController();
  let activeUrl: string | undefined;
  let queue = buildQueue(batch.samples, options.startIndex ?? 0);
  let running = false;

  function runWorker() {
    if (running) return;
    running = true;

    void (async () => {
      while (!controller.signal.aborted) {
        const resource = queue.shift();
        if (!resource) return;
        if (loadedUrls.has(resource.url)) continue;

        activeUrl = resource.url;
        try {
          await preloadResource(resource, controller.signal);
        } catch (error) {
          if (controller.signal.aborted) return;
          console.warn(error);
        } finally {
          activeUrl = undefined;
        }
      }
    })()
      .catch((error) => {
        if (!controller.signal.aborted) console.warn(error);
      })
      .finally(() => {
        running = false;
        if (!controller.signal.aborted && queue.length > 0) runWorker();
      });
  }

  runWorker();

  return {
    abort: () => controller.abort(),
    reprioritize: (index: number) => {
      if (controller.signal.aborted) return;
      queue = buildQueue(batch.samples, index, activeUrl);
      runWorker();
    }
  };
}
