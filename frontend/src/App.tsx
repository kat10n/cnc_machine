import { useCallback, useEffect, useMemo, useState } from 'react';
import { csvParseRows } from 'd3-dsv';
import { api, errorText, sourceUrl } from './api/client';
import type { RunRecord, ViewKind } from './api/types';
import { useRunData } from './hooks/useRunData';
import { readScreenState, writeScreenState, type ScreenState } from './lib/url';
import { dateTimeMsk } from './lib/format';
import { Landing } from './features/new-run/Landing';
import { operationKey } from './features/route/RouteTable';
import { RouteBoard } from './features/route/RouteBoard';
import { OperationPanel } from './features/route/OperationPanel';
import { ForecastView } from './features/forecast/ForecastView';
import { DocumentsView } from './features/documents/DocumentsView';
import { ComparisonView } from './features/comparison/ComparisonView';
import { ChangeDialog } from './features/comparison/ChangeDialog';
import { HistoryPanel } from './features/history/HistoryPanel';
import { RulesView } from './features/rules/RulesView';
import { PartViewer } from './features/model/PartViewer';
import { statusLabel } from './components/StatusBadge';
import { ToastProvider, useToast } from './components/Toast';
import { OfflineBar, StateBlock } from './components/States';
import { SourceLink } from './components/SourceLink';
import { WorkDialog } from './components/WorkDialog';
import { IconDoc, IconHistory, IconLayers, IconUpload, IconAlert } from './components/Icons';

const views: Record<ViewKind, string> = {
  route: 'Маршрут',
  forecast: 'Прогноз',
  documents: 'Документы',
  comparison: 'Сравнение',
  rules: 'Правила цеха',
};

function useNames(runId?: string) {
  const [names, setNames] = useState(new Map<string, string>());
  useEffect(() => {
    setNames(new Map());
    if (!runId) return;
    const abort = new AbortController();
    fetch(sourceUrl(runId, 'A05_02'), { signal: abort.signal })
      .then(async (response) => {
        if (!response.ok) return;
        const [head, ...rows] = csvParseRows((await response.text()).replace(/^\uFEFF/, ''));
        if (!head) return;
        const code = head.indexOf('operation_id'),
          name = head.indexOf('operation_name');
        if (code >= 0 && name >= 0 && !abort.signal.aborted)
          setNames(
            new Map(rows.filter((r) => r[code] && r[name]).map((r) => [r[code]!, r[name]!])),
          );
      })
      .catch(() => {});
    return () => abort.abort();
  }, [runId]);
  return names;
}

function Workspace() {
  const [screen, setScreen] = useState(readScreenState);
  const [history, setHistory] = useState(false);
  const [dialog, setDialog] = useState<'upload' | 'change' | 'operation' | null>(null);
  const [opening, setOpening] = useState(!screen.runId);
  const [connectionError, setConnectionError] = useState('');
  const [connectionAttempt, retryConnection] = useState(0);
  const { notify } = useToast();
  const navigate = useCallback((patch: Partial<ScreenState>, mode: 'push' | 'replace' = 'push') => {
    const next = { ...readScreenState(), ...patch };
    writeScreenState(next, mode);
    setScreen(next);
    setDialog(null);
    setHistory(false);
  }, []);
  useEffect(() => {
    const pop = () => {
      setScreen(readScreenState());
      setDialog(null);
      setHistory(false);
    };
    window.addEventListener('popstate', pop);
    return () => window.removeEventListener('popstate', pop);
  }, []);
  useEffect(() => {
    if (readScreenState().runId) return;
    setOpening(true);
    setConnectionError('');
    const abort = new AbortController();
    api
      .listRuns(1, 0, abort.signal)
      .then((list) => {
        if (!abort.signal.aborted && !readScreenState().runId && list[0])
          navigate(
            {
              runId: list[0].run_id,
              view: list[0].parent_run_id ? 'comparison' : 'route',
              opUid: null,
            },
            'replace',
          );
      })
      .catch((reason) => {
        if (!abort.signal.aborted) setConnectionError(errorText(reason));
      })
      .finally(() => {
        if (!abort.signal.aborted) setOpening(false);
      });
    return () => abort.abort();
  }, [navigate, connectionAttempt]);
  const { run, result, comparison, loading, error, comparisonError, refresh } = useRunData(
    screen.runId,
    screen.view === 'comparison',
  );
  const names = useNames(result?.run.run_id);
  const operations = result?.operations;
  const selected = useMemo(
    () => operations?.find((v) => operationKey(v) === screen.opUid) ?? operations?.[0] ?? null,
    [operations, screen.opUid],
  );
  const openRun = (id: string, op: string | null = null) =>
    navigate({ runId: id, view: 'route', opUid: op });
  const created = (r: RunRecord) => {
    notify({ tone: 'ok', title: 'Расчёт запущен', text: r.part_id });
    navigate({ runId: r.run_id, view: r.parent_run_id ? 'comparison' : 'route', opUid: null });
  };
  const waiting = run?.status === 'queued' || run?.status === 'running';
  const stopped =
    run?.status === 'blocked' || run?.status === 'needs_engineer' || run?.status === 'failed';
  const summary = result?.documents.find((d) => d.kind === 'input_summary');
  useEffect(() => {
    document.title =
      (run ? run.part_id + ' · ' + views[screen.view] : 'Рабочее место') + ' — ЧПУ.Технолог';
  }, [run, screen.view]);
  return (
    <>
      <header className="app-mast">
        <div className="mast-inner">
          <span className="wordmark">
            <i>
              <IconLayers size={23} />
            </i>
            ЧПУ<span>.ТЕХНОЛОГ</span>
          </span>
          {run && <span className="mast-project">{run.part_id}</span>}
          <div className="mast-actions">
            <button className="mast-history" onClick={() => setHistory(true)}>
              <IconHistory size={17} />
              История
            </button>
            {run && (
              <button className="accent-action" onClick={() => setDialog('upload')}>
                <IconUpload size={16} />
                Загрузить ZIP
              </button>
            )}
          </div>
        </div>
      </header>
      <main className="bench">
        {!screen.runId && connectionError && (
          <OfflineBar message={connectionError} onRetry={() => retryConnection((n) => n + 1)} />
        )}
        {!screen.runId &&
          (opening ? (
            <p role="status">Загрузка рабочего места…</p>
          ) : (
            <div className="entry">
              <h1>Новый расчёт</h1>
              <Landing onCreated={created} />
            </div>
          ))}
        {screen.runId && !run && !error && <p role="status">Открываем расчёт…</p>}
        {error && <OfflineBar message={error} onRetry={refresh} />}
        {screen.runId && !run && error && (
          <button className="btn btn--primary" onClick={() => setDialog('upload')}>
            Новый расчёт
          </button>
        )}
        {run && (
          <>
            <div className="project-heading">
              <div>
                <p className="overline">Рабочее место технолога</p>
                <h1>
                  {run.part_id}
                  <span className="heading-slash">/</span>
                  <span>
                    {run.parent_run_id && screen.view === 'comparison'
                      ? 'Пересчёт маршрута'
                      : 'Технологический процесс'}
                  </span>
                </h1>
              </div>
              <div className="project-version">
                <b>
                  {run.mode === 'fixture' ? 'Учебный расчёт · ' : ''}
                  {run.revision}
                </b>
                <span>{dateTimeMsk(run.created_at)}</span>
              </div>
            </div>
            <nav className="bench-tabs" aria-label="Разделы расчёта">
              {(Object.keys(views) as ViewKind[])
                .filter((v) => v !== 'comparison' || run.parent_run_id)
                .map((v) => (
                  <button
                    key={v}
                    aria-current={screen.view === v ? 'page' : undefined}
                    onClick={() => navigate({ view: v })}
                  >
                    {views[v]}
                  </button>
                ))}
            </nav>
            {waiting && (
              <p role="status" className="work-notice">
                {statusLabel(run.status)} · Страница обновится автоматически.
              </p>
            )}
            {stopped && (
              <div className={'stop-banner ' + run.status} role="status">
                <IconAlert size={24} />
                <div>
                  <h2>
                    {run.status === 'blocked' ? 'Маршрут заблокирован' : statusLabel(run.status)}
                  </h2>
                  <p>{run.reason || 'Смотрите замечания расчёта.'}</p>
                </div>
              </div>
            )}
            <div className="bench-layout">
              <aside className="project-side">
                <section className="file-box">
                  <header className="block-head">
                    <h2>Файлы проекта</h2>
                    <IconLayers size={17} />
                  </header>
                  <div className="file-line">
                    <IconDoc size={23} />
                    <div>
                      <strong>Комплект {run.part_id}</strong>
                      <small>Исходные данные · ZIP</small>
                    </div>
                  </div>
                  {run.parent_run_id && (
                    <a className="file-line" href={sourceUrl(run.run_id, 'A10_03')}>
                      <IconDoc size={23} />
                      <div>
                        <strong>Изменение условий</strong>
                        <small>Активный файл · CSV</small>
                      </div>
                    </a>
                  )}
                  <button
                    className="change-button"
                    disabled={waiting || run.status === 'failed'}
                    onClick={() => setDialog('change')}
                  >
                    <IconUpload size={15} />
                    Загрузить CSV изменений
                  </button>
                </section>
                {screen.view === 'route' && result && !waiting && (
                  <PartViewer
                    key={run.run_id}
                    runId={run.run_id}
                    summary={summary?.artifact_id}
                    elements={selected?.operation.feature_ids ?? []}
                  />
                )}
                {screen.view === 'route' && result?.job && (
                  <dl className="part-facts">
                    <div>
                      <dt>Материал</dt>
                      <dd>{result.job.material}</dd>
                    </div>
                    <div>
                      <dt>Партия</dt>
                      <dd>{result.job.lot_size} шт.</dd>
                    </div>
                  </dl>
                )}
              </aside>
              <div className="bench-content">
                {screen.view === 'route' && result && (
                  <RouteBoard
                    result={result}
                    selected={selected}
                    names={names}
                    onSelect={(v) => navigate({ opUid: operationKey(v) }, 'replace')}
                    onDetail={() => setDialog('operation')}
                    onDocuments={() => navigate({ view: 'documents' })}
                  />
                )}
                {screen.view === 'route' && !!result?.issues.length && (
                  <section className="board-block">
                    <h2>Замечания расчёта</h2>
                    {result.issues.map((i, k) => (
                      <p className="issue-line" key={k}>
                        {i.message} <SourceLink runId={run.run_id} source={i.source} />
                      </p>
                    ))}
                  </section>
                )}
                {screen.view === 'forecast' && (
                  <ForecastView forecast={result?.forecast ?? null} mode={run.mode} />
                )}
                {screen.view === 'documents' && (
                  <DocumentsView
                    runId={run.run_id}
                    documents={result?.documents ?? []}
                    operationsCount={operations?.length ?? 0}
                  />
                )}
                {screen.view === 'comparison' &&
                  (comparison ? (
                    <ComparisonView
                      comparison={comparison}
                      runId={run.run_id}
                      onOpenRun={openRun}
                    />
                  ) : (
                    <StateBlock
                      title={loading || waiting ? 'Готовим сравнение' : 'Сравнение недоступно'}
                      text={comparisonError ?? run.reason ?? ''}
                    />
                  ))}
                {screen.view === 'rules' && result?.context && (
                  <RulesView key={run.run_id} runId={run.run_id} rules={result.rules} />
                )}
                {stopped && run.parent_run_id && (screen.view !== 'comparison' || !comparison) && (
                  <button
                    className="btn btn--secondary"
                    onClick={() => openRun(run.parent_run_id!)}
                  >
                    Открыть исходный расчёт
                  </button>
                )}
              </div>
            </div>
          </>
        )}
      </main>
      {history && (
        <HistoryPanel
          activeRunId={run?.run_id ?? null}
          onOpen={openRun}
          onClose={() => setHistory(false)}
        />
      )}
      {dialog === 'upload' && (
        <WorkDialog title="Загрузить комплект детали" onClose={() => setDialog(null)}>
          <Landing onCreated={created} />
        </WorkDialog>
      )}
      {dialog === 'operation' && run && selected && (
        <WorkDialog title={'Операция ' + selected.operation.number} onClose={() => setDialog(null)}>
          <OperationPanel runId={run.run_id} view={selected} issues={result?.issues ?? []} />
        </WorkDialog>
      )}
      {dialog === 'change' && run && (
        <ChangeDialog parent={run} onClose={() => setDialog(null)} onCreated={created} />
      )}
    </>
  );
}
export function App() {
  return (
    <ToastProvider>
      <Workspace />
    </ToastProvider>
  );
}
