import { useEffect, useRef, useState } from 'react';
import workerUrl from './step.worker.js?url&no-inline';
import libraryUrl from 'occt-import-js/dist/occt-import-js.js?url';
import wasmUrl from 'occt-import-js/dist/occt-import-js.wasm?url';
import { readFeatures, readStep, type Feature, type Mesh } from './data';
import { draw, home, prepareModel, type Camera, type Drawing } from './drawing';

interface Props {
  runId: string;
  summary?: string;
  elements: string[];
}
export function PartViewer({ runId, summary, elements }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [model, setModel] = useState<Drawing | null>(null),
    [features, setFeatures] = useState<Feature[]>([]);
  const [error, setError] = useState('');
  const [camera, setCamera] = useState<Camera>(home);
  const drag = useRef<{ id: number; x: number; y: number } | null>(null);
  useEffect(() => {
    const request = new AbortController();
    const worker = new Worker(workerUrl);
    setError('');
    setModel(null);
    setCamera(home);
    setFeatures([]);
    worker.onerror = () => {
      if (!request.signal.aborted) setError('Не удалось загрузить модуль просмотра.');
      worker.terminate();
    };
    worker.onmessage = (event: MessageEvent<{ meshes?: Mesh[]; error?: string }>) => {
      if (request.signal.aborted) return;
      try {
        if (!event.data.meshes) throw new Error(event.data.error);
        setModel(prepareModel(event.data.meshes));
      } catch (e) {
        setError(e instanceof Error ? e.message : 'Ошибка построения модели.');
      }
      worker.terminate();
    };
    Promise.all([
      readStep(runId, request.signal),
      readFeatures(runId, summary, request.signal).catch(() => []),
    ])
      .then(([buffer, items]) => {
        if (request.signal.aborted) return;
        setFeatures(items);
        worker.postMessage(
          {
            buffer,
            features: items,
            library: new URL(libraryUrl, location.href).href,
            wasm: new URL(wasmUrl, location.href).href,
          },
          [buffer],
        );
      })
      .catch((e) => {
        if (!request.signal.aborted) setError(e.message);
        worker.terminate();
      });
    return () => {
      request.abort();
      worker.terminate();
    };
  }, [runId, summary]);
  useEffect(() => {
    const node = canvas.current;
    if (!node || !model) return;
    let frame = 0;
    const paint = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => draw(node, model, camera, features, elements));
    };
    const observer = new ResizeObserver(paint);
    observer.observe(node);
    paint();
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [model, camera, features, elements]);
  function rotate(dx: number, dy: number) {
    setCamera((old) => ({
      ...old,
      yaw: old.yaw - dx * 0.009,
      pitch: Math.max(-1.56, Math.min(1.56, old.pitch + dy * 0.009)),
    }));
  }
  function zoom(factor: number) {
    setCamera((c) => ({ ...c, zoom: Math.max(0.4, Math.min(3, c.zoom * factor)) }));
  }
  const locationLabels = elements.flatMap((id) =>
    model?.linkedElements.has(id)
      ? [id]
      : features.some((feature) => feature.id === id && feature.point)
        ? [id + ' (центр)']
        : [],
  );
  const selectionLabel =
    !model || !elements.length
      ? 'Общий вид'
      : locationLabels.length
        ? locationLabels.join(' · ')
        : 'Без привязки к модели';
  return (
    <section className="part-viewer" aria-label="Модель детали">
      <div className="viewer-head">
        <h2>3D-модель детали</h2>
        <span>STEP</span>
      </div>
      <div className="drawing-area">
        <canvas
          ref={canvas}
          title="Зажмите левую кнопку мыши и потяните для вращения"
          tabIndex={0}
          aria-label="Трёхмерная модель. Вращайте мышью или клавишами со стрелками."
          onPointerDown={(e) => {
            if (e.button !== 0) return;
            e.currentTarget.setPointerCapture(e.pointerId);
            drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY };
          }}
          onPointerMove={(e) => {
            const d = drag.current;
            if (!d || d.id !== e.pointerId) return;
            rotate(e.clientX - d.x, e.clientY - d.y);
            d.x = e.clientX;
            d.y = e.clientY;
          }}
          onLostPointerCapture={() => {
            drag.current = null;
          }}
          onKeyDown={(e) => {
            const keys: Record<string, [number, number]> = {
              ArrowLeft: [-12, 0],
              ArrowRight: [12, 0],
              ArrowUp: [0, -12],
              ArrowDown: [0, 12],
            };
            const move = keys[e.key];
            if (move) {
              e.preventDefault();
              rotate(...move);
            }
          }}
        />
        {!model && (
          <p className="viewer-message" role="status">
            {error || 'Чтение модели STEP…'}
          </p>
        )}
      </div>
      <div className="viewer-tools">
        <span aria-live="polite">{selectionLabel}</span>
        <button disabled={!model} onClick={() => zoom(0.85)} aria-label="Уменьшить">
          −
        </button>
        <button disabled={!model} onClick={() => zoom(1.18)} aria-label="Увеличить">
          +
        </button>
        <button
          disabled={!model}
          onClick={() => setCamera(home)}
          title="Исходный вид"
          aria-label="Исходный вид"
        >
          ↺
        </button>
      </div>
    </section>
  );
}
