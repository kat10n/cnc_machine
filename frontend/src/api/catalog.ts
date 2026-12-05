import { ApiError, NetworkError, sourceUrl, toApiError } from './client';

// Sources are immutable within one run. Keep a bounded cache in this tab only.
const snapshots = new Map<string, string>();
const retryDelays = [2000, 6000];

function pause(ms: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal.throwIfAborted();
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel);
      resolve();
    }, ms);
    function cancel() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener('abort', cancel, { once: true });
  });
}

export async function retryCatalogRead<T>(read: (attemptSignal: AbortSignal) => Promise<T>, signal: AbortSignal): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    signal.throwIfAborted();
    const attemptSignal = AbortSignal.any([signal, AbortSignal.timeout(20_000)]);
    try {
      return await read(attemptSignal);
    } catch (error) {
      signal.throwIfAborted();
      const interrupted = attemptSignal.aborted || error instanceof NetworkError || error instanceof TypeError ||
        (error instanceof ApiError && [502, 503, 504].includes(error.status));
      if (!interrupted) throw error;
      const delay = retryDelays[attempt];
      if (delay === undefined) {
        throw new NetworkError('Связь с сервером расчётов прервалась. Повторите загрузку справочника.');
      }
      await pause(delay, signal);
    }
  }
}

export async function readCatalogSource(runId: string, fileId: string, signal: AbortSignal) {
  const url = sourceUrl(runId, fileId);
  return retryCatalogRead(async attemptSignal => {
    const cached = snapshots.get(url);
    if (cached !== undefined) return cached;
    const response = await fetch(url, { signal: attemptSignal });
    if (!response.ok) throw await toApiError(response);
    const text = await response.text();
    signal.throwIfAborted();
    if (snapshots.size >= 32 && !snapshots.has(url)) snapshots.delete(snapshots.keys().next().value!);
    snapshots.set(url, text);
    return text;
  }, signal);
}
