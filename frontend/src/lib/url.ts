/**
 * Состояние экрана живёт в URL: /?run=<uuid>&view=route|forecast|documents|comparison&op=<op_uid>
 * Данные всегда восстанавливаются с API, поэтому ссылку можно передать коллеге
 * и открыть после перезапуска контейнеров.
 */

import type { ViewKind } from '../api/types';

export interface ScreenState {
  runId: string | null;
  view: ViewKind;
  opUid: string | null;
  runTrace: boolean;
}

const VIEWS: ViewKind[] = ['route', 'forecast', 'documents', 'comparison', 'rules'];

function isView(value: string | null): value is ViewKind {
  return value !== null && (VIEWS as string[]).includes(value);
}

export function readScreenState(search = window.location.search): ScreenState {
  const params = new URLSearchParams(search);
  const view = params.get('view');
  return {
    runId: params.get('run'),
    view: isView(view) ? view : 'route',
    opUid: params.get('op'),
    runTrace: params.get('trace') === '1',
  };
}

export function writeScreenState(next: ScreenState, mode: 'push' | 'replace' = 'push'): void {
  const params = new URLSearchParams();
  if (next.runId) params.set('run', next.runId);
  if (next.runId && next.view !== 'route') params.set('view', next.view);
  if (next.runId && next.opUid) params.set('op', next.opUid);
  if (next.runTrace) params.set('trace', '1');
  const query = params.toString();
  const url = query ? `?${query}` : window.location.pathname;
  if (mode === 'replace') window.history.replaceState(null, '', url);
  else window.history.pushState(null, '', url);
}
