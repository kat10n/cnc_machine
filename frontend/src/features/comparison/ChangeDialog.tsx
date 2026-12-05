import { useEffect, useRef, useState } from 'react';
import { api, MAX_CHANGE_BYTES, errorCode, errorText, isAbort, newIdempotencyKey } from '../../api/client';
import type { RunRecord } from '../../api/types';
import { fileSize } from '../../lib/format';
import { IconClose, IconUpload } from '../../components/Icons';
import { StateBlock } from '../../components/States';

interface Props {
  parent: RunRecord;
  onCreated: (child: RunRecord) => void;
  onClose: () => void;
}

/**
 * Загружает изменение цеха CSV (до 64 КиБ) и создаёт дочерний расчёт.
 * Авторитетная версия доступности берётся из ответа сервера, не из предпросмотра.
 */
export function ChangeDialog({ parent, onCreated, onClose }: Props) {
  const [change, setChange] = useState<File | null>(null);
  const [key, setKey] = useState(newIdempotencyKey);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<{ code: string | null; text: string } | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  const fileError = (() => {
    if (!change) return null;
    if (!change.name.toLowerCase().endsWith('.csv')) return 'Нужен файл CSV.';
    if (change.size > MAX_CHANGE_BYTES) return `Файл больше ${fileSize(MAX_CHANGE_BYTES)}.`;
    return null;
  })();

  const submit = async () => {
    if (!change || fileError || pending.current) return;
    const request = new AbortController();
    pending.current = request;
    setSubmitting(true);
    setError(null);
    try {
      const child = await api.recalculate(parent.run_id, { change, idempotencyKey: key, signal: request.signal });
      if (!request.signal.aborted) onCreated(child);
    } catch (submitError) {
      if (isAbort(submitError)) return;
      setError({ code: errorCode(submitError), text: errorText(submitError) });
    } finally {
      pending.current = null;
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="change-title"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 75,
        background: 'rgb(20 22 26 / 32%)',
        display: 'grid',
        placeItems: 'center',
        padding: 16,
      }}
      onClick={() => { if (!pending.current) onClose(); }}
      onKeyDown={(event) => {
        if (event.key === 'Escape' && !pending.current) onClose();
      }}
    >
      <form
        className="form-card"
        style={{ width: 'min(520px, 100%)', gap: 16 }}
        onClick={(event) => event.stopPropagation()}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <header className="form-card__head">
          <div className="row">
            <h2 className="form-card__title" id="change-title">
              Изменение цеха
            </h2>
            <span className="spacer" />
            <button
              type="button"
              className="btn btn--quiet"
              onClick={onClose}
              disabled={submitting}
              aria-label="Закрыть"
            >
              <IconClose size={16} />
            </button>
          </div>
          <p className="small muted">
            Родительская версия: <span className="mono">{parent.part_id}</span> ·{' '}
            {parent.revision} · {parent.run_id.slice(0, 8)}
          </p>
        </header>

        <div className={`dropzone${change ? ' dropzone--filled' : ''}`}>
          <span className="dropzone__icon" aria-hidden="true">
            <IconUpload size={18} />
          </span>
          <div className="dropzone__body">
            <span className="dropzone__title">{change ? change.name : 'CSV изменения доступности'}</span>
            <span className="dropzone__meta">
              {change ? fileSize(change.size) : 'machine_id, available, scenario, note'}
            </span>
          </div>
          <input
            ref={inputRef}
            id="change-file"
            aria-label="CSV изменения доступности"
            type="file"
            accept=".csv,text/csv"
            className="sr-only"
            disabled={submitting}
            onChange={(event) => {
              setChange(event.target.files?.item(0) ?? null);
              setKey(newIdempotencyKey());
              setError(null);
            }}
          />
          <button type="button" className="btn btn--secondary" autoFocus disabled={submitting} onClick={() => inputRef.current?.click()}>
            Выбрать
          </button>
        </div>

        <p className="small muted">
          {fileError ??
            'Загрузите выданный CSV. Значение yes снимает предыдущее исключение станка.'}
        </p>

        {error ? <StateBlock tone="danger" title="Пересчёт не запущен" code={error.code} text={error.text} /> : null}

        <div className="form-card__actions">
          <button className="btn btn--primary" type="submit" disabled={!change || Boolean(fileError) || submitting}>
            {submitting ? 'Отправляем…' : 'Рассчитать заново'}
          </button>
          <button type="button" className="btn btn--ghost" onClick={onClose} disabled={submitting}>
            Отмена
          </button>
        </div>
      </form>
    </div>
  );
}
