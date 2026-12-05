import { useCallback, useEffect, useRef, useState } from 'react';
import { api, errorText } from '../../api/client';
import type { RunRecord } from '../../api/types';
import { dateTimeMsk, plural } from '../../lib/format';
import { StatusBadge } from '../../components/StatusBadge';
import { WorkDialog } from '../../components/WorkDialog';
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

  const activeRequest = useRef<AbortController | null>(null);
  const load = useCallback(async (nextOffset: number) => {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    setLoading(true);
    try {
      const page = await api.listRuns(PAGE, nextOffset, controller.signal);
      if (controller.signal.aborted) return;
      setRuns(current => {
        if (nextOffset === 0) return page;
        const known = new Set(current.map(run => run.run_id));
        return [...current, ...page.filter(run => !known.has(run.run_id))];
      });
      setExhausted(page.length < PAGE);
      setOffset(nextOffset);
      setError(null);
    } catch (reason) {
      if (!controller.signal.aborted) setError(errorText(reason));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(0);
    return () => activeRequest.current?.abort();
  }, [load]);

  return (
    <WorkDialog title="История расчётов" className="history-dialog" onClose={onClose}>
      <div className="history-list" aria-busy={loading}>
        {error ? (
          <div className="card__body">
            <div className="offline-bar" role="alert">
              {error}
              <span className="spacer" />
              <button
                type="button"
                className="btn btn--quiet"
                onClick={() => void load(runs.length ? offset + PAGE : 0)}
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
            <span className="history-row__heading">
              <strong>{run.part_id}</strong>
              <StatusBadge status={run.status} />
            </span>
            <span className="history-row__revision">{run.revision}</span>
            <span className="history-row__meta">
              <time dateTime={run.created_at}>{dateTimeMsk(run.created_at)}</time>
              {run.parent_run_id && <span>Пересчёт</span>}
              {run.mode === 'fixture' && <span>Учебный расчёт</span>}
              <code title={run.run_id}>{run.run_id.slice(0, 8)}</code>
            </span>
          </button>
        ))}

        {loading ? (
          <div className="card__body">
            <div className="progress-line" aria-hidden="true" />
          </div>
        ) : null}
      </div>

      <footer className="history-footer">
        <span>Показано {runs.length} {plural(runs.length, 'запуск', 'запуска', 'запусков')}</span>
        {!exhausted && !error && (
          <button type="button" className="btn btn--secondary" disabled={loading}
                  onClick={() => void load(offset + PAGE)}>
            Показать ещё
          </button>
        )}
      </footer>
    </WorkDialog>
  );
}
