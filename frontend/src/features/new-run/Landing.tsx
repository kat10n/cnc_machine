import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';
import {
  api,
  MAX_BUNDLE_BYTES,
  errorCode,
  errorText,
  newIdempotencyKey,
} from '../../api/client';
import type { RunMode, RunRecord } from '../../api/types';
import { fileSize } from '../../lib/format';
import { IconUpload } from '../../components/Icons';
import { StateBlock } from '../../components/States';

const PART_PATTERN = /^[\w-]+$/;

interface Props {
  onCreated: (run: RunRecord) => void;
}

export function Landing({ onCreated }: Props) {
  const [bundle, setBundle] = useState<File | null>(null);
  const [partId, setPartId] = useState('');
  const [revision, setRevision] = useState('');
  const [mode, setMode] = useState<RunMode>('live');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<{ title: string; code: string | null; text: string } | null>(
    null,
  );
  const [dragOver, setDragOver] = useState(false);

  const [key, setKey] = useState(newIdempotencyKey);
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Любая правка полей готовит новую отправку — и новый ключ идемпотентности.
  const resetKey = useCallback(() => setKey(newIdempotencyKey()), []);

  useEffect(() => () => abortRef.current?.abort(), []);

  const partError = useMemo(() => {
    if (!partId) return null;
    if (!PART_PATTERN.test(partId)) return 'Допустимы латинские буквы, цифры, дефис и подчёркивание.';
    if (partId.length > 50) return 'Не длиннее 50 символов.';
    return null;
  }, [partId]);

  const revisionError = useMemo(() => {
    if (!revision) return null;
    return revision.length > 100 ? 'Не длиннее 100 символов.' : null;
  }, [revision]);

  const fileError = useMemo(() => {
    if (!bundle) return null;
    if (!bundle.name.toLowerCase().endsWith('.zip')) return 'Выберите комплект детали в формате ZIP.';
    if (bundle.size > MAX_BUNDLE_BYTES) {
      return `Архив больше ${fileSize(MAX_BUNDLE_BYTES)}. Уменьшите комплект.`;
    }
    return null;
  }, [bundle]);

  const canSubmit =
    Boolean(bundle) && Boolean(partId) && Boolean(revision.trim()) && !partError && !revisionError && !fileError;

  const acceptFile = (file: File | null) => {
    setBundle(file);
    setError(null);
    resetKey();
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragOver(false);
    const file = event.dataTransfer.files.item(0);
    if (file) acceptFile(file);
  };

  const submit = async () => {
    if (!bundle || !canSubmit || abortRef.current) return;
    setSubmitting(true);
    setError(null);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const run = await api.submitRun({
        bundle,
        part_id: partId,
        revision,
        mode,
        idempotencyKey: key,
        signal: controller.signal,
      });
      if (!controller.signal.aborted) onCreated(run);
    } catch (submitError) {
      setError({
        title: 'Расчёт не запущен',
        code: errorCode(submitError),
        text: errorText(submitError),
      });
    } finally {
      abortRef.current = null;
      setSubmitting(false);
    }
  };

  return (
    <div className="hero">
      <form
        className="form-card"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
        aria-label="Новый расчёт"
      >
        <div
          className={`dropzone${bundle ? ' dropzone--filled' : ''}`}
          onDragOver={(event) => {
            event.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={onDrop}
          data-dragover={dragOver || undefined}
        >
          <span className="dropzone__icon" aria-hidden="true">
            <IconUpload size={18} />
          </span>
          <div className="dropzone__body">
            <span className="dropzone__title">
              {bundle ? bundle.name : 'Комплект детали'}
            </span>
            <span className="dropzone__meta">
              {bundle
                ? `${fileSize(bundle.size)}`
                : `ZIP до ${fileSize(MAX_BUNDLE_BYTES)}`}
            </span>
          </div>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            className="sr-only"
            id="bundle-file"
            aria-label="Комплект детали в формате ZIP"
            aria-describedby={fileError ? "bundle-hint" : undefined}
            onChange={(event) => acceptFile(event.target.files?.item(0) ?? null)}
          />
          <button
            type="button"
            className="btn btn--secondary"
            onClick={() => inputRef.current?.click()}
          >
            Выбрать ZIP
          </button>
        </div>
        {fileError && <span id="bundle-hint" className="field__error">{fileError}</span>}

        <div className="form-row">
          <div className="field">
            <label className="field__label" htmlFor="part-id">
              Обозначение детали
            </label>
            <input
              id="part-id"
              className="input"
              value={partId}
              placeholder="Например, NP-04"
              maxLength={50}
              autoComplete="off"
              spellCheck={false}
              aria-invalid={Boolean(partError)}
              aria-describedby={partError ? "part-id-hint" : undefined}
              onChange={(event) => {
                setPartId(event.target.value.trim());
                resetKey();
              }}
            />
            {partError && <span id="part-id-hint" className="field__error">{partError}</span>}
          </div>

          <div className="field">
            <label className="field__label" htmlFor="revision">
              Версия комплекта
            </label>
            <input
              id="revision"
              className="input"
              value={revision}
              placeholder="Например, 01"
              maxLength={100}
              autoComplete="off"
              spellCheck={false}
              aria-invalid={Boolean(revisionError)}
              aria-describedby={revisionError ? "revision-hint" : undefined}
              onChange={(event) => {
                setRevision(event.target.value);
                resetKey();
              }}
            />
            {revisionError && <span id="revision-hint" className="field__error">{revisionError}</span>}
          </div>
        </div>

        <div className="field">
          <span className="field__label">Режим</span>
          <div className="segmented" role="group" aria-label="Режим расчёта">
            <button
              type="button"
              className="segmented__item"
              aria-pressed={mode === 'live'}
              onClick={() => {
                setMode('live');
                resetKey();
              }}
            >
              Рабочий
            </button>
            <button
              type="button"
              className="segmented__item"
              aria-pressed={mode === 'fixture'}
              onClick={() => {
                setMode('fixture');
                resetKey();
              }}
            >
              Учебный
            </button>
          </div>
          {mode === 'fixture' && <span>Учебный пример NP-04</span>}
        </div>

        {error ? (
          <StateBlock tone="danger" title={error.title} code={error.code} text={error.text} />
        ) : null}

        <div className="form-card__actions">
          <button className="btn btn--primary btn--lg" type="submit" disabled={!canSubmit || submitting}>
            {submitting ? 'Запускаем…' : 'Рассчитать маршрут'}
          </button>

        </div>

        {submitting ? (
          <div className="progress-line" role="presentation" aria-hidden="true" />
        ) : null}

      </form>
    </div>
  );
}
