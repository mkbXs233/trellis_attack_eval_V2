import '@google/model-viewer';
import React, { useEffect, useState } from 'react';
import { Maximize2, RotateCcw } from 'lucide-react';

type Props = {
  title: string;
  src: string;
  sizeBytes?: number;
};

function formatBytes(value?: number): string {
  if (!Number.isFinite(value) || !value) return 'size unknown';
  if (value >= 1024 * 1024 * 1024) return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`;
  if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`;
  if (value >= 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${value} B`;
}

function getAssetSource(src: string): string {
  try {
    const url = new URL(src, window.location.href);
    return url.origin === window.location.origin ? '同源回源' : url.host;
  } catch {
    return '同源回源';
  }
}

export function ModelViewer({ title, src, sizeBytes }: Props) {
  const ModelViewerElement = 'model-viewer' as unknown as React.ElementType;
  const [viewerKey, setViewerKey] = useState(0);
  const [failed, setFailed] = useState(false);
  const assetSource = getAssetSource(src);

  useEffect(() => {
    setFailed(false);
    setViewerKey(0);
  }, [src]);

  function handleError() {
    setFailed(true);
  }

  function resetCamera() {
    setFailed(false);
    setViewerKey((value) => value + 1);
  }

  function openInNewTab() {
    window.open(src, '_blank', 'noopener,noreferrer');
  }

  return (
    <section className="model-card">
      <div className="panel-header compact">
        <div>
          <span className="eyebrow">GLB Viewer</span>
          <h3>{title}</h3>
          <div className="model-meta">
            <span>{formatBytes(sizeBytes)}</span>
            <span>{assetSource}</span>
          </div>
        </div>
        <div className="inline-actions">
          <button type="button" className="icon-button" onClick={resetCamera} title="重置视角">
            <RotateCcw size={16} />
          </button>
          <button type="button" className="icon-button" onClick={openInNewTab} title="新窗口打开模型">
            <Maximize2 size={16} />
          </button>
        </div>
      </div>
      {failed ? (
        <div className="model-error-box">
          <strong>GLB 加载失败</strong>
          <span>{src}</span>
          <button type="button" className="secondary-button" onClick={resetCamera}>重新加载</button>
        </div>
      ) : (
        <ModelViewerElement
          key={`${src}-${viewerKey}`}
          src={src}
          alt={title}
          crossorigin="anonymous"
          camera-controls
          interaction-prompt="auto"
          exposure="0.95"
          shadow-intensity="1"
          environment-image="neutral"
          loading="eager"
          reveal="auto"
          camera-orbit="35deg 70deg 2.8m"
          field-of-view="28deg"
          style={{ width: '100%', height: '330px', background: 'linear-gradient(145deg, #08111f, #101525)' }}
          onError={handleError}
        />
      )}
    </section>
  );
}
