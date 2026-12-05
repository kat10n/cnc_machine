import { useCallback, useEffect, useState } from 'react';
import { api, errorText } from '../../api/client';
import type { RunRecord } from '../../api/types';
import { dateTimeMsk, plural } from '../../lib/format';
import { StatusBadge } from '../../components/StatusBadge';
import { IconArrowRight, IconClose, IconRefresh } from '../../components/Icons';
import { EmptyState } from '../../components/States';

const PAGE = 25;

interface Props {
  activeRunId: string | null;
  onOpen: (runId: string) => void;
  onClose: () => void;
}

/**
 * История запусков с простой пагинацией limit/offset.
 * Из строки открывается конкретный UUID — ссылкой можно поделиться.
 */
export function HistoryPanel({ activeRunId, onOpen, onClose }: Props) {
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exhausted, setExhausted] = useState(false);

  const load = useCallback(
    async (nextOffset: number, signal: AbortSignal) => {
      setLoading(true);
      try {
        const page = await api.listRuns(PAGE, nextOffset, signal);
        setRuns((current) => (nextOffset === 0 ? page : [...current, ...page]));
        setExhausted(page.length < PAGE);
        setOffset(nextOffset);
        setError(null);
      } catch (listError) {
        if (signal.aborted) return;
        setError(errorText(listError));
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(0, controller.signal);
    return () => controller.abort();
  }, [load]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="История расчётов"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 70,
        background: 'rgb(20 22 26 / 32%)',
        display: 'flex',
        justifyContent: 'flex-end',
      }}
      onClick={onClose}
    >
      <div
        className="card"
        style={{
          width: 'min(560px, 100%)',
          height: '100%',
          borderRadius: 0,
          display: 'flex',
          flexDirection: 'column',
          boxShadow: 'var(--shadow-lg)',
        }}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="card__head">
          <h2 className="card__title">История расчётов</h2>
          <span className="spacer" />
          <button type="button" className="btn btn--quiet" onClick={onClose} aria-label="Закрыть">
            <IconClose size={16} />
          </button>
        </div>

        <div style={{ flex: 1, overflow: 'auto' }}>
          {error ? (
            <div className="card__body">
              <div className="offline-bar" role="alert">
                {error}
                <span className="spacer" />
                <button
                  type="button"
                  className="btn btn--quiet"
                  onClick={() => {
                    const controller = new AbortController();
                    void load(0, controller.signal);
                  }}
                >
                  Повторить
                </button>
              </div>
            </div>
          ) : null}

          {!error && !runs.length && !loading ? (
            <EmptyState
              title="Расчётов пока нет"
              text="Загрузите ZIP с комплектом — первый расчёт появится здесь."
            />
          ) : null}

          {runs.map((run) => (
            <button
              key={run.run_id}
              type="button"
              className="history-row"
              onClick={() => onOpen(run.run_id)}
              aria-current={run.run_id === activeRunId}
            >
              <span className="history-row__part">
                {run.part_id}
                <span className="small muted">{run.revision}</span>
                {run.parent_run_id ? <span className="chip chip--accent">пересчёт</span> : null}
              </span>
              <StatusBadge status={run.status} />
              <span className="history-row__time">{dateTimeMsk(run.created_at)}</span>
              <span className="history-row__details small muted">
                {run.mode === 'fixture' ? 'учебный' : 'рабочий'} · {run.run_id.slice(0, 8)}
              </span>
              <IconArrowRight size={15} className="muted" />
            </button>
          ))}

          {loading ? (
            <div className="card__body">
              <div className="progress-line" aria-hidden="true" />
            </div>
          ) : null}
        </div>

        <div className="card__head" style={{ borderTop: '1px solid var(--line-faint)', borderBottom: 0 }}>
          <span className="small muted">
            Показано {runs.length} {plural(runs.length, 'запуск', 'запуска', 'запусков')}
          </span>
          <span className="spacer" />
          <button
            type="button"
            className="btn btn--secondary"
            disabled={exhausted || loading}
            onClick={() => {
              const controller = new AbortController();
              void load(offset + PAGE, controller.signal);
            }}
          >
            <IconRefresh size={14} />
            {exhausted ? 'Больше нет' : 'Показать ещё'}
          </button>
        </div>
      </div>
    </div>
  );
}
