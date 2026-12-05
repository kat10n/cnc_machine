import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError, errorText, isAbort, NetworkError } from '../api/client';
import { isTerminal, type Comparison, type RunRecord, type RunResult } from '../api/types';

/** Пауза опроса: 1,8 с соответствует спокойному обновлению статуса из брифа. */
const POLL_INTERVAL_MS = 1800;
const MAX_BACKOFF_MS = 8000;

export interface RunDataState {
  run: RunRecord | null;
  result: RunResult | null;
  comparison: Comparison | null;
  loading: boolean;
  error: string | null;
  notFound: boolean;
  comparisonError: string | null;
  refresh: () => void;
}

/**
 * Один цикл опроса на активный запуск. Поздний ответ прошлого запуска
 * отбрасывается: перед установкой состояния сверяется текущий runId.
 */
export function useRunData(runId: string | null, withComparison: boolean): RunDataState {
  const [run, setRun] = useState<RunRecord | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const activeId = useRef<string | null>(null);

  const refresh = useCallback(() => setTick((value) => value + 1), []);

  useEffect(() => {
    const isNewRun = activeId.current !== runId;
    activeId.current = runId;
    setComparisonError(null);
    setNotFound(false);

    // Ручное «Обновить» не должно размонтировать экран: сбрасываем данные
    // только при смене запуска, а не при повторном чтении того же UUID.
    if (isNewRun) {
      setRun(null);
      setResult(null);
      setComparison(null);
      setError(null);
    }

    if (!runId) {
      setLoading(false);
      return;
    }

    let cancelled = false;
    let timer: number | undefined;
    let delay = POLL_INTERVAL_MS;
    let consecutiveFailures = 0;

    const controller = new AbortController();
    setLoading(true);

    const schedule = (ms: number) => {
      timer = window.setTimeout(loop, ms);
    };

    const loop = async () => {
      if (cancelled || activeId.current !== runId) return;
      try {
        const current = await api.getRun(runId, controller.signal);
        if (cancelled || activeId.current !== runId) return;

        setRun(current);

        if (isTerminal(current.status)) {
          if (current.status !== 'failed') {
            const payload = await api.getResult(runId, controller.signal);
            if (cancelled || activeId.current !== runId) return;
            setResult(payload);
          } else {
            setResult(null);
          }

          if (withComparison && current.parent_run_id && current.status !== 'failed') {
            try {
              const diff = await api.getComparison(runId, controller.signal);
              if (!cancelled && activeId.current === runId) setComparison(diff);
            } catch (comparisonError) {
              if (!isAbort(comparisonError) && !cancelled) {
                // Сравнение недоступно отдельно от статуса: показываем причину в блоке сравнения.
                setComparison(null);
                setComparisonError(errorText(comparisonError));
              }
            }
          }

          setLoading(false);
          setError(null);
          return;
        }

        consecutiveFailures = 0;
        delay = POLL_INTERVAL_MS;
        setLoading(false);
        setError(null);
        schedule(POLL_INTERVAL_MS);
      } catch (requestError) {
        if (cancelled || isAbort(requestError)) return;
        const message = errorText(requestError);
        const status = requestError instanceof ApiError ? requestError.status : undefined;
        setNotFound(status === 404);
        setError(message);
        setLoading(false);
        delay = Math.min(MAX_BACKOFF_MS, delay * 1.6);
        consecutiveFailures += 1;
        const retryable = requestError instanceof NetworkError ||
          (status !== undefined && status >= 500) ||
          (requestError instanceof ApiError && requestError.code === 'RESULT_NOT_READY');
        if (retryable && consecutiveFailures < 5) schedule(delay);
      }
    };

    void loop();

    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
      controller.abort();
    };
  }, [runId, withComparison, tick]);

  const showingCurrent = activeId.current === runId;
  return {
    run: run?.run_id === runId ? run : null,
    result: result?.run.run_id === runId ? result : null,
    comparison: comparison?.after_run_id === runId ? comparison : null,
    loading: !showingCurrent || loading,
    error: showingCurrent ? error : null,
    notFound: showingCurrent && notFound,
    comparisonError: showingCurrent ? comparisonError : null,
    refresh,
  };
}
