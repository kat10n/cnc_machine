/**
 * Единый HTTP-клиент. Отвечает за:
 * - разбор ошибок FastAPI (detail: {code,message} | массив валидации | не-JSON прокси);
 * - идемпотентность POST;
 * - отмену запросов (AbortController);
 * - построение относительных ссылок на артефакты и источники.
 *
 * Все URL относительные: в разработке их проксирует Vite, в поставке — контейнер API.
 */

import type {
  Comparison,
  RunMode,
  RunRecord,
  RunResult,
  RuleQuestionAnswer,
} from './types';

export const MAX_BUNDLE_BYTES = 32 * 1024 * 1024; // 32 МиБ
export const MAX_CHANGE_BYTES = 64 * 1024; // 64 КиБ
export const API_PREFIX = '/api/v1/runs';

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly payload: unknown;

  constructor(status: number, code: string, message: string, payload?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

export class NetworkError extends Error {
  constructor(message = 'Нет связи с сервером расчётов.') {
    super(message);
    this.name = 'NetworkError';
  }
}

export class AbortedError extends Error {
  constructor() {
    super('Запрос отменён.');
    this.name = 'AbortedError';
  }
}

interface FastApiValidationItem {
  loc?: (string | number)[];
  msg?: string;
  type?: string;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function describeValidation(items: unknown): string | null {
  if (!Array.isArray(items)) return null;
  const messages = items
    .map((item) => {
      if (!isRecord(item)) return null;
      const { msg, loc } = item as FastApiValidationItem;
      const field = Array.isArray(loc) ? loc.filter((part) => part !== 'body').join('.') : '';
      if (!msg) return null;
      return field ? `${field}: ${msg}` : msg;
    })
    .filter((value): value is string => Boolean(value));
  return messages.length ? messages.join('; ') : null;
}

async function toApiError(response: Response): Promise<ApiError> {
  const status = response.status;
  const contentType = response.headers.get('content-type') ?? '';

  if (!contentType.includes('application/json')) {
    const text = await response.text().catch(() => '');
    const trimmed = text.trim().slice(0, 300);
    return new ApiError(
      status,
      `HTTP_${status}`,
      trimmed && !trimmed.startsWith('<')
        ? trimmed
        : 'Сервер вернул ответ, который не является JSON. Проверьте прокси и адрес API.',
      text,
    );
  }

  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    return new ApiError(status, `HTTP_${status}`, 'Не удалось разобрать ответ сервера.');
  }

  const detail = isRecord(body) ? body.detail : undefined;

  if (isRecord(detail) && typeof detail.code === 'string' && typeof detail.message === 'string') {
    return new ApiError(status, detail.code, detail.message, body);
  }

  const validation = describeValidation(detail);
  if (validation) {
    return new ApiError(status, 'VALIDATION_ERROR', validation, body);
  }

  if (typeof detail === 'string') {
    return new ApiError(status, `HTTP_${status}`, detail, body);
  }

  return new ApiError(status, `HTTP_${status}`, `Запрос отклонён (HTTP ${status}).`, body);
}

interface RequestOptions {
  signal?: AbortSignal;
  headers?: Record<string, string>;
}

/** Тело запроса с заголовками в виде простого объекта: заголовки собираются явно. */
interface JsonInit extends Omit<RequestInit, 'headers'> {
  headers?: Record<string, string>;
}

async function request<T>(path: string, init: JsonInit, options: RequestOptions = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      signal: options.signal,
      headers: { Accept: 'application/json', ...options.headers, ...init.headers },
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new AbortedError();
    if (options.signal?.aborted) throw new AbortedError();
    throw new NetworkError();
  }

  if (!response.ok) throw await toApiError(response);

  if (response.status === 204) return undefined as T;

  try {
    return (await response.json()) as T;
  } catch {
    throw new ApiError(response.status, 'INVALID_JSON', 'Сервер вернул некорректный JSON.');
  }
}

export function newIdempotencyKey(): string {
  const cryptoApi = globalThis.crypto;
  if (cryptoApi && 'randomUUID' in cryptoApi) return cryptoApi.randomUUID();
  return `key-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export interface SubmitRunInput {
  bundle: File;
  part_id: string;
  revision: string;
  mode: RunMode;
  idempotencyKey: string;
  signal?: AbortSignal;
}

export interface RecalculateInput {
  change: File;
  idempotencyKey: string;
  signal?: AbortSignal;
}

export const api = {
  listRuns(limit = 25, offset = 0, signal?: AbortSignal): Promise<RunRecord[]> {
    return request(`${API_PREFIX}?limit=${limit}&offset=${offset}`, { method: 'GET' }, { signal });
  },

  getRun(runId: string, signal?: AbortSignal): Promise<RunRecord> {
    return request(`${API_PREFIX}/${encodeURIComponent(runId)}`, { method: 'GET' }, { signal });
  },

  getResult(runId: string, signal?: AbortSignal): Promise<RunResult> {
    return request(`${API_PREFIX}/${encodeURIComponent(runId)}/result`, { method: 'GET' }, { signal });
  },

  getComparison(runId: string, signal?: AbortSignal): Promise<Comparison> {
    return request(`${API_PREFIX}/${encodeURIComponent(runId)}/comparison`, { method: 'GET' }, { signal });
  },

  submitRun(input: SubmitRunInput): Promise<RunRecord> {
    const form = new FormData();
    form.append('bundle', input.bundle, input.bundle.name);
    form.append('part_id', input.part_id);
    form.append('revision', input.revision);
    form.append('mode', input.mode);
    return request<RunRecord>(
      API_PREFIX,
      { method: 'POST', body: form, headers: { 'Idempotency-Key': input.idempotencyKey } },
      { signal: input.signal },
    );
  },

  recalculate(runId: string, input: RecalculateInput): Promise<RunRecord> {
    const form = new FormData();
    form.append('change', input.change, input.change.name);
    return request<RunRecord>(
      `${API_PREFIX}/${encodeURIComponent(runId)}/recalculations`,
      { method: 'POST', body: form, headers: { 'Idempotency-Key': input.idempotencyKey } },
      { signal: input.signal },
    );
  },

  askRuleQuestion(
    runId: string,
    body: { question: string; method: 'search' | 'alice' },
    signal?: AbortSignal,
  ): Promise<RuleQuestionAnswer> {
    return request(
      `${API_PREFIX}/${encodeURIComponent(runId)}/rule-questions`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      },
      { signal },
    );
  },

  health(signal?: AbortSignal): Promise<{ status: string }> {
    return request('/health', { method: 'GET' }, { signal });
  },
};

/** Относительные ссылки: каждый сегмент кодируется отдельно. */
export function artifactUrl(runId: string, artifactId: string): string {
  return `${API_PREFIX}/${encodeURIComponent(runId)}/artifacts/${encodeURIComponent(artifactId)}`;
}

export function sourceUrl(runId: string, fileId: string): string {
  return `${API_PREFIX}/${encodeURIComponent(runId)}/sources/${encodeURIComponent(fileId)}`;
}

export function isAbort(error: unknown): boolean {
  return error instanceof AbortedError;
}

export function errorText(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof NetworkError) return error.message;
  if (error instanceof Error) return error.message;
  return 'Неизвестная ошибка.';
}

export function errorCode(error: unknown): string | null {
  if (error instanceof ApiError) return error.code;
  if (error instanceof NetworkError) return 'NETWORK';
  return null;
}
