import { useEffect, useRef, useState } from 'react';
import workerUrl from './step.worker.js?url&no-inline';
import libraryUrl from 'occt-import-js/dist/occt-import-js.js?url';
import wasmUrl from 'occt-import-js/dist/occt-import-js.wasm?url';
import { readGeometry, readStep, type Geometry, type Mesh, type Point } from './data';
import type { OperationView } from '../../api/types';
import { formatLimits } from '../../lib/format';
import { axes, dimension, featureSize, type Annotation, type Axis } from './annotations';
import { draw, home, prepareModel, type Camera, type Drawing } from './drawing';

interface Props {
  runId: string;
  summary?: string;
  operation: OperationView | null;
  stock?: Point;
}
export function PartViewer({ runId, summary, operation, stock }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [model, setModel] = useState<Drawing | null>(null),
    [geometry, setGeometry] = useState<Geometry>({ features: [] });
  const [mode, setMode] = useState<'operation' | 'bounds'>('operation');
  const [axis, setAxis] = useState<Axis>(0);
  const [choice, setChoice] = useState({ op: '', feature: '' });
  const elements = operation?.operation.feature_ids ?? [];
  const number = operation?.operation.number ?? '';
  const focus = choice.op === number && elements.includes(choice.feature) ? choice.feature : elements[0];
  const feature = geometry.features.find(f => f.id === focus);
  const showBounds = mode === 'bounds' || !elements.length;
  const bounds = geometry.bounds ?? model?.span;
  const approx = geometry.bounds ? '' : '≈ ';
  const extentValue = (index: Axis) => bounds ? approx + dimension(geometry.bounds ? bounds[index] : Number(bounds[index].toPrecision(4))) : '';
  const size = feature ? featureSize(feature) : '';
  const requirements = operation?.requirements.filter(r => r.feature_id === focus && (r.lower != null || r.upper != null)) ?? [];
  const control = requirements.find(r => /диаметр|глубина/i.test(r.parameter)) ?? requirements[0];
  const cutting = operation?.transitions.filter(t => t.depth_mm != null) ?? [];
  const annotation: Annotation | undefined = showBounds && bounds
    ? { kind: 'extent', axis, label: axes[axis] + '  ' + extentValue(axis) + ' мм' }
    : feature && { kind: 'feature', feature, label: [feature.id, size || feature.kind].join(' · ') };
  const [error, setError] = useState('');
  const [camera, setCamera] = useState<Camera>(home);
  const drag = useRef<{ id: number; x: number; y: number } | null>(null);
  useEffect(() => {
    const request = new AbortController();
    const worker = new Worker(workerUrl);
    setError('');
    setModel(null);
    setCamera(home);
    setGeometry({ features: [] });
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
      readGeometry(runId, summary, request.signal).catch(() => ({ features: [] })),
    ])
      .then(([buffer, items]) => {
        if (request.signal.aborted) return;
        setGeometry(items);
        worker.postMessage(
          {
            buffer,
            features: items.features,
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
      frame = requestAnimationFrame(() => draw(node, model, camera, showBounds ? [] : elements, annotation));
    };
    const observer = new ResizeObserver(paint);
    observer.observe(node);
    paint();
    return () => {
      observer.disconnect();
      cancelAnimationFrame(frame);
    };
  }, [model, camera, elements, showBounds, annotation]);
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
  return (
    <section className="part-viewer" aria-label="Модель детали">
      <div className="viewer-head">
        <h2>3D-модель детали</h2>
        <span>STEP</span>
      </div>
      <div className="inspection-tabs" role="group" aria-label="Размеры на модели">
        <button aria-pressed={!showBounds} disabled={!elements.length} onClick={() => setMode('operation')}>
          По операции{number && ' ' + number}
        </button>
        <button aria-pressed={showBounds} onClick={() => setMode('bounds')}>Габариты</button>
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
        {showBounds ? <span>По осям модели</span>
          : elements.length > 1 ? <label className="element-choice">Элемент
              <select aria-label="Элемент операции" value={focus}
                onChange={event => setChoice({ op: number, feature: event.target.value })}>
                {elements.map(id => <option key={id} value={id}>{id}</option>)}
              </select>
            </label>
          : <span>{focus}</span>}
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
      <div className="inspection-readout" aria-live="polite">
        {showBounds ? <>
          <div className="inspection-caption">{geometry.bounds ? 'Габариты готовой детали' : 'Габариты по сетке STEP'} · мм</div>
          {bounds && <div className="extent-picker" role="group" aria-label="Размерная линия">
            {axes.map((name, index) => <button key={name} aria-pressed={axis === index}
              onClick={() => setAxis(index as Axis)}>{name} <b>{extentValue(index as Axis)}</b></button>)}
          </div>}
          {stock && <p>Заготовка по заданию <strong>{stock.map(dimension).join(' × ')} мм</strong></p>}
        </> : <>
          {feature && <p className="feature-measure"><b>{feature.kind}</b>
            <span>{[size, feature.depth !== undefined && 'глубина ' + dimension(feature.depth) + ' мм'].filter(Boolean).join(' · ')}</span>
          </p>}
          {model && !feature?.point && !model.linkedElements.has(focus ?? '') &&
            <p>Для этого элемента нет привязки к модели.</p>}
          {control && <p>{control.parameter.replace(/ макс$/i, '')} по требованиям <strong>
            {formatLimits(control.lower, control.upper, control.unit)}</strong></p>}
          {cutting.length > 0 && <details className="cutting-depth" key={number}>
            <summary>Глубина резания по переходам</summary>
            {cutting.map(t => <p key={t.transition_code}>{t.transition_code} <strong>{dimension(t.depth_mm!)} мм</strong></p>)}
          </details>}
        </>}
      </div>
    </section>
  );
}
