import { FileLink } from './components/FilePreview';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { api, errorText, sourceUrl } from './api/client';
import type { RunRecord, ViewKind } from './api/types';
import { useRunData } from './hooks/useRunData';
import { readScreenState, writeScreenState, type ScreenState } from './lib/url';
import { Landing } from './features/new-run/Landing';
import { operationKey } from './features/route/RouteTable';
import { RouteBoard } from './features/route/RouteBoard';
import { OperationPanel } from './features/route/OperationPanel';
import { ForecastView } from './features/forecast/ForecastView';
import { DocumentsView } from './features/documents/DocumentsView';
import { ComparisonView } from './features/comparison/ComparisonView';
import { ChangeDialog } from './features/comparison/ChangeDialog';
import { HistoryPanel } from './features/history/HistoryPanel';
import { isMachine, operationName, useCatalog } from './features/route/useCatalog';
import { PartViewer } from './features/model/PartViewer';
import { statusLabel } from './components/StatusBadge';
import { ToastProvider, useToast } from './components/Toast';
import { OfflineBar, StateBlock } from './components/States';
import { SourceLink } from './components/SourceLink';
import { WorkDialog } from './components/WorkDialog';
import { InstallPage, installUrl } from './features/install/InstallPage';
import { IconDoc, IconDownload, IconHistory, IconLayers, IconUpload, IconAlert } from './components/Icons';

const isDesktop = import.meta.env.MODE === 'desktop' || window.cncDesktop === true;

const views: Record<ViewKind, string> = {
  route: 'Маршрут',
  forecast: 'Прогноз',
  documents: 'Документы',
  comparison: 'Сравнение',
};

function Workspace() {
  const [screen, setScreen] = useState(readScreenState);
  const [history, setHistory] = useState(false);
  const [dialog, setDialog] = useState<'upload' | 'operation' | null>(null);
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
  const catalogRun = result?.run.run_id;
  const names = useCatalog(catalogRun, 'A05_02', 'operation_id', operationName);
  const machines = useCatalog(catalogRun, 'A05_01', 'machine_id', isMachine);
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
  const availableViews = (Object.keys(views) as ViewKind[]).filter(v => v !== 'comparison' || run?.parent_run_id);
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
          <div className="mast-actions">
            <button className="mast-history" title="История" aria-label="История" onClick={() => setHistory(true)}>
              <IconHistory size={17} />
              История
            </button>
            <button className="accent-action" title="Загрузить ZIP" aria-label="Загрузить ZIP" onClick={() => {
              const file = document.querySelector<HTMLInputElement>('.entry input[type="file"]');
              if (file) file.click();
              else setDialog('upload');
            }} disabled={opening && !screen.runId}>
              <IconUpload size={16} />
              Загрузить ZIP
            </button>
            {!isDesktop && (
              <a className="mast-download" title="Скачать приложение" aria-label="Скачать приложение" href={installUrl(true)}>
                <IconDownload size={18} />
                <span>Скачать приложение</span>
              </a>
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
              <h1>
                {run.parent_run_id && screen.view === 'comparison'
                  ? 'Пересчёт маршрута'
                  : 'Технологический процесс'}
              </h1>
            </div>
            <nav className="bench-tabs" aria-label="Разделы расчёта">
              <select aria-label="Раздел расчёта" value={screen.view} onChange={(event) => navigate({ view: event.target.value as ViewKind })}>
                {availableViews.map(v => <option key={v} value={v}>{views[v]}</option>)}
              </select>
              {availableViews.map((v) => (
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
                {statusLabel(run.status)}…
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
            <div className="bench-layout" data-view={screen.view}>
              <aside className="project-side">
                {screen.view === 'route' && result && !waiting && (
                  <div className="model-card">
                    <PartViewer
                      key={run.run_id}
                      runId={run.run_id}
                      summary={summary?.artifact_id}
                      operation={selected}
                      stock={result.job?.stock_mm}
                    />
                    {result.job && (
                      <dl className="part-facts">
                        <div><dt>Материал</dt><dd>{result.job.material}</dd></div>
                        <div><dt>Партия</dt><dd>{result.job.lot_size} шт.</dd></div>
                      </dl>
                    )}
                  </div>
                )}
                <section className="file-box">
                  <header className="block-head">
                    <h2>Файлы проекта</h2>
                  </header>
                  <div className="file-line">
                    <IconDoc size={23} />
                    <div>
                      <strong>Комплект {run.part_id}</strong>
                    </div>
                    <span className="file-format">ZIP</span>
                  </div>
                  {run.parent_run_id && (
                    <FileLink className="file-line" href={sourceUrl(run.run_id, 'A10_03')}>
                      <IconDoc size={23} />
                      <div>
                        <strong>Изменение условий</strong>
                      </div>
                      <span className="file-format">CSV</span>
                    </FileLink>
                  )}
                  <ChangeDialog key={run.run_id} parent={run} onCreated={created} />
                </section>
              </aside>
              <div className="bench-content">
                {screen.view === 'route' && result && (
                  <RouteBoard
                    result={result}
                    selected={selected}
                    names={names}
                    machines={machines}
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
                    sketchIssues={result?.sketch_issues}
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
                    <>
                      <StateBlock
                        title={loading || waiting ? 'Готовим сравнение' : 'Сравнение недоступно'}
                        text={comparisonError ?? ''}
                      />
                      {comparisonError && <button className="btn btn--secondary" onClick={refresh}>
                        Повторить загрузку сравнения
                      </button>}
                    </>
                  ))}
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
    </>
  );
}
export function App() {
  if (!isDesktop && new URLSearchParams(location.search).get('page') === 'install') return <InstallPage />;
  return (
    <ToastProvider>
      <Workspace />
    </ToastProvider>
  );
}
