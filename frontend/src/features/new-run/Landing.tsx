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
import { IconAlert, IconUpload } from '../../components/Icons';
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
    if (!bundle.name.toLowerCase().endsWith('.zip')) return 'Нужен архив ZIP с комплектом участника.';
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
      <section className="hero__copy">
        <span className="hero__mark">Т1 · ЧПУ</span>
        <h1 className="hero__title">Рабочее место технолога</h1>
        <p className="hero__lead">
          Загрузите комплект детали — система проведёт его через шесть ролей, назначит операции на
          доступные станки с учётом прогноза и выпустит комплект технологических карт.
        </p>
        <ul className="hero__points">
          <li className="hero__point">
            <span className="hero__point-index">1</span>
            <span>
              Маршрут с обоснованием выбора станка и причинами отсева кандидатов.
            </span>
          </li>
          <li className="hero__point">
            <span className="hero__point-index">2</span>
            <span>
              Индекс риска на 24 часа по каждому станку — отдельно от доступности из смены.
            </span>
          </li>
          <li className="hero__point">
            <span className="hero__point-index">3</span>
            <span>
              Изменение цеха даёт дочерний расчёт и сравнение версий по устойчивому ключу операции.
            </span>
          </li>
        </ul>
      </section>

      <form
        className="form-card"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
        aria-labelledby="new-run-title"
      >
        <header className="form-card__head">
          <h2 className="form-card__title" id="new-run-title">
            Новый расчёт
          </h2>
          <p className="small muted">
            Сервер распознаёт содержимое архива. Имя файла не считается обозначением детали.
          </p>
        </header>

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
              {bundle ? bundle.name : 'ZIP с комплектом участника'}
            </span>
            <span className="dropzone__meta">
              {bundle
                ? `${fileSize(bundle.size)} · нажмите, чтобы заменить`
                : `Перетащите файл или выберите · до ${fileSize(MAX_BUNDLE_BYTES)}`}
            </span>
          </div>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            className="sr-only"
            id="bundle-file"
            aria-describedby="bundle-hint"
            onChange={(event) => acceptFile(event.target.files?.item(0) ?? null)}
          />
          <button
            type="button"
            className="btn btn--secondary"
            onClick={() => inputRef.current?.click()}
          >
            Выбрать
          </button>
        </div>
        <span id="bundle-hint" className="field__hint">
          {fileError ? <span className="field__error">{fileError}</span> : 'ZIP до 32 МБ.'}
        </span>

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
              aria-describedby="part-id-hint"
              onChange={(event) => {
                setPartId(event.target.value.trim());
                resetKey();
              }}
            />
            <span id="part-id-hint" className="field__hint">
              {partError ?? 'Как в задании: обозначение из комплекта.'}
            </span>
          </div>

          <div className="field">
            <label className="field__label" htmlFor="revision">
              Ревизия
            </label>
            <input
              id="revision"
              className="input"
              value={revision}
              placeholder="training-v1"
              maxLength={100}
              autoComplete="off"
              spellCheck={false}
              aria-invalid={Boolean(revisionError)}
              aria-describedby="revision-hint"
              onChange={(event) => {
                setRevision(event.target.value);
                resetKey();
              }}
            />
            <span id="revision-hint" className="field__hint">
              {revisionError ?? 'Метка команды для этой версии расчёта.'}
            </span>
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
          <span className="field__hint">
            {mode === 'live'
              ? 'Живой прогон по текущей выдаче комплекта.'
              : 'Репетиция на учебном примере NP-04. Работает, если на сервере включён CNC_ALLOW_FIXTURES.'}
          </span>
        </div>

        {error ? (
          <StateBlock tone="danger" title={error.title} code={error.code} text={error.text} />
        ) : null}

        <div className="form-card__actions">
          <button className="btn btn--primary btn--lg" type="submit" disabled={!canSubmit || submitting}>
            {submitting ? 'Запускаем…' : 'Рассчитать маршрут'}
          </button>
          <span className="small muted">
            {canSubmit ? 'Расчёт выполняется на сервере.' : 'Заполните архив, деталь и ревизию.'}
          </span>
        </div>

        {submitting ? (
          <div className="progress-line" role="presentation" aria-hidden="true" />
        ) : null}

        {error?.code === 'NETWORK' ? (
          <p className="small muted">
            <IconAlert size={13} /> Проверьте, что API доступен, и повторите отправку — она уже
            подготовлена с тем же ключом.
          </p>
        ) : null}
      </form>
    </div>
  );
}
