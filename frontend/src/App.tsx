import { useCallback, useEffect, useMemo, useState } from 'react';
import type { OperationView, RunRecord, ViewKind } from './api/types';
import { useRunData } from './hooks/useRunData';
import { readScreenState, writeScreenState, type ScreenState } from './lib/url';
import { dateTimeMsk, duration, shortId } from './lib/format';
import { Landing } from './features/new-run/Landing';
import { RouteTable, operationKey } from './features/route/RouteTable';
import { OperationPanel } from './features/route/OperationPanel';
import { ForecastView } from './features/forecast/ForecastView';
import { DocumentsView } from './features/documents/DocumentsView';
import { ComparisonView } from './features/comparison/ComparisonView';
import { ChangeDialog } from './features/comparison/ChangeDialog';
import { HistoryPanel } from './features/history/HistoryPanel';
import { RulesView } from './features/rules/RulesView';
import { StatusBadge, ModeBadge } from './components/StatusBadge';
import { ToastProvider, useToast } from './components/Toast';
import { OfflineBar, StateBlock } from './components/States';
import { SourceLink } from './components/SourceLink';
import {
  IconArrowRight,
  IconCopy,
  IconHistory,
  IconInfo,
  IconPlus,
  IconRefresh,
  IconUpload,
} from './components/Icons';

const VIEW_TITLES: Record<ViewKind, string> = {
  route: 'Маршрут',
  forecast: 'Прогноз',
  documents: 'Документы',
  comparison: 'Сравнение',
  rules: 'Правила',
};

function CopyButton({ value, label }: { value: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };
  return (
    <button type="button" className="uuid" onClick={() => void copy()} title={`${label}: ${value}`}>
      <IconCopy size={11} />
      {copied ? 'скопировано' : value}
    </button>
  );
}

function WaitingCard({ run }: { run: RunRecord }) {
  return (
    <div className="card" style={{ marginTop: 20 }}>
      <div className="card__body">
        <div className="row" style={{ marginBottom: 16 }}>
          <StatusBadge status={run.status} />
          <span className="small muted">
            Ожидание {duration(run.created_at, run.updated_at)} · страницу можно закрыть, задача
            продолжится на сервере
          </span>
        </div>
        <div className="progress-line" aria-hidden="true" />
        <p className="small muted" style={{ marginTop: 16 }}>
          Сервер не передаёт процент и номер текущего агента. Состояние обновляется каждые
          несколько секунд; при долгом ожидании проверьте процесс <span className="mono">pipeline</span> на
          стенде.
        </p>
      </div>
    </div>
  );
}

function Workspace() {
  const [screen, setScreen] = useState<ScreenState>(() => readScreenState());
  const [historyOpen, setHistoryOpen] = useState(false);
  const [changeOpen, setChangeOpen] = useState(false);
  const { notify } = useToast();

  useEffect(() => {
    const onPop = () => setScreen(readScreenState());
    window.addEventListener('popstate', onPop);
    return () => window.removeEventListener('popstate', onPop);
  }, []);

  const navigate = useCallback(
    (patch: Partial<ScreenState>, mode: 'push' | 'replace' = 'push') => {
      // Источник истины — URL: так состояние переживает обновление страницы
      // и не расходится с историей браузера при двойном рендере.
      const current = readScreenState();
      const next = { ...current, ...patch };
      writeScreenState(next, mode);
      setScreen(next);
    },
    [],
  );

  const withComparison = screen.view === 'comparison';
  const { run, result, comparison, loading, error, offline, refresh } = useRunData(
    screen.runId,
    withComparison,
  );

  const operations = result?.operations ?? [];

  const selected = useMemo<OperationView | null>(() => {
    if (!operations.length) return null;
    if (!screen.opUid) return operations[0] ?? null;
    return operations.find((view) => operationKey(view) === screen.opUid) ?? operations[0] ?? null;
  }, [operations, screen.opUid]);

  const documents = result?.documents ?? [];

  const tabs = useMemo<ViewKind[]>(() => {
    const base: ViewKind[] = ['route', 'forecast', 'documents', 'rules'];
    return run?.parent_run_id ? [...base.slice(0, 3), 'comparison', ...base.slice(3)] : base;
  }, [run?.parent_run_id]);

  useEffect(() => {
    document.title = run ? `${run.part_id} · ${VIEW_TITLES[screen.view]} — Т1` : 'Т1 · Рабочее место технолога';
  }, [run, screen.view]);

  const openRun = useCallback(
    (runId: string) => {
      setHistoryOpen(false);
      navigate({ runId, view: 'route', opUid: null });
    },
    [navigate],
  );

  const openDocument = useCallback(
    (artifactId: string) => {
      if (!screen.runId) return;
      window.open(
        `/api/v1/runs/${encodeURIComponent(screen.runId)}/artifacts/${encodeURIComponent(artifactId)}`,
        '_blank',
        'noopener',
      );
    },
    [screen.runId],
  );

  const body = (() => {
    if (!screen.runId) {
      return (
        <div className="page page--narrow">
          <Landing
            onCreated={(created) => {
              notify({ tone: 'ok', title: 'Расчёт запущен', text: `${created.part_id} · ${created.revision}` });
              navigate({ runId: created.run_id, view: 'route', opUid: null });
            }}
          />
        </div>
      );
    }

    if (!run && loading) {
      return (
        <div className="page">
          <div className="progress-line" aria-hidden="true" />
        </div>
      );
    }

    if (!run && error) {
      return (
        <div className="page page--narrow">
          <StateBlock
            tone="danger"
            title="Запуск не найден"
            text={error}
            actions={
              <button type="button" className="btn btn--primary" onClick={() => navigate({ runId: null, view: 'route', opUid: null })}>
                Новый расчёт
              </button>
            }
          />
        </div>
      );
    }

    if (!run) return null;

    const waiting = run.status === 'queued' || run.status === 'running';
    const failed = run.status === 'failed';

    return (
      <div className="page">
        <div className="stack">
          <section className="runbar" aria-label="Сведения о расчёте">
            <div className="runbar__id">
              <div className="runbar__part">
                {run.part_id}
                <span className="runbar__rev">{run.revision}</span>
                <ModeBadge mode={run.mode} />
                <StatusBadge status={run.status} />
              </div>
              <div className="runbar__meta">
                <span className="runbar__meta-item">Создан {dateTimeMsk(run.created_at)}</span>
                {result?.context ? (
                  <span className="runbar__meta-item">
                    Срез прогноза {dateTimeMsk(result.context.as_of)}
                  </span>
                ) : null}
                {result?.job ? (
                  <span className="runbar__meta-item">
                    {result.job.material} · партия {result.job.lot_size}
                  </span>
                ) : null}
                {result?.attempts ? (
                  <span className="runbar__meta-item">попыток планирования: {result.attempts}</span>
                ) : null}
                {run.parent_run_id ? (
                  <button
                    type="button"
                    className="btn btn--quiet"
                    onClick={() => openRun(run.parent_run_id as string)}
                  >
                    родитель {shortId(run.parent_run_id)}
                  </button>
                ) : null}
              </div>
            </div>
            <span className="runbar__spacer" />
            <div className="runbar__actions">
              <CopyButton value={run.run_id} label="UUID запуска" />
              <button type="button" className="btn btn--ghost" onClick={refresh} disabled={loading}>
                <IconRefresh size={14} /> Обновить
              </button>
              <button type="button" className="btn btn--secondary" onClick={() => setHistoryOpen(true)}>
                <IconHistory size={14} /> История
              </button>
              <button
                type="button"
                className="btn btn--secondary"
                disabled={!['completed', 'blocked', 'needs_engineer'].includes(run.status)}
                title={
                  ['completed', 'blocked', 'needs_engineer'].includes(run.status)
                    ? 'Загрузить CSV изменения цеха'
                    : 'Пересчёт доступен после сохранённого результата'
                }
                onClick={() => setChangeOpen(true)}
              >
                <IconUpload size={14} /> Изменение цеха
              </button>
              <button
                type="button"
                className="btn btn--primary"
                onClick={() => navigate({ runId: null, view: 'route', opUid: null })}
              >
                <IconPlus size={14} /> Новый расчёт
              </button>
            </div>
          </section>

          {offline && error ? <OfflineBar message={error} onRetry={refresh} /> : null}

          <nav className="tabs" role="tablist" aria-label="Разделы результата">
            {tabs.map((tab) => (
              <button
                key={tab}
                type="button"
                role="tab"
                className="tab"
                aria-selected={screen.view === tab}
                onClick={() => navigate({ view: tab, opUid: tab === 'route' ? screen.opUid : null })}
              >
                {VIEW_TITLES[tab]}
                {tab === 'route' && operations.length ? (
                  <span className="tab__count">{operations.length}</span>
                ) : null}
                {tab === 'documents' && documents.length ? (
                  <span className="tab__count">{documents.length}</span>
                ) : null}
                {tab === 'comparison' && comparison?.changes.length ? (
                  <span className="tab__count">{comparison.changes.length}</span>
                ) : null}
              </button>
            ))}
          </nav>

          {waiting ? <WaitingCard run={run} /> : null}

          {failed ? (
            <StateBlock
              tone="danger"
              title="Расчёт завершился технической ошибкой"
              code={run.error_code}
              text={run.reason ?? 'Сервер не передал описание ошибки.'}
              actions={
                <>
                  {run.parent_run_id ? (
                    <button
                      type="button"
                      className="btn btn--secondary"
                      onClick={() => openRun(run.parent_run_id as string)}
                    >
                      Открыть предыдущую версию
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="btn btn--primary"
                    onClick={() => navigate({ runId: null, view: 'route', opUid: null })}
                  >
                    Создать новый расчёт
                  </button>
                </>
              }
            />
          ) : null}

          {run.status === 'blocked' || run.status === 'needs_engineer' ? (
            <StateBlock
              tone={run.status === 'blocked' ? 'danger' : 'warn'}
              title={run.status === 'blocked' ? 'Расчёт заблокирован' : 'Требуется решение технолога'}
              code={run.error_code}
              text={run.reason ?? 'Причина передана в замечаниях ниже.'}
              actions={
                <>
                  {run.parent_run_id ? (
                    <button
                      type="button"
                      className="btn btn--secondary"
                      onClick={() => openRun(run.parent_run_id as string)}
                    >
                      Открыть прежний комплект
                    </button>
                  ) : null}
                </>
              }
            />
          ) : null}

          {screen.view === 'route' ? (
            <div className="workspace">
              <div className="workspace__main">
                <div className="card card--flush">
                  <div className="card__head">
                    <h2 className="card__title">Маршрут</h2>
                    <span className="spacer" />
                    <span className="small muted">
                      {operations.length ? `${operations.length} операций` : 'нет операций'}
                    </span>
                  </div>
                  {operations.length ? (
                    <RouteTable
                      operations={operations}
                      issues={result?.issues ?? []}
                      selectedKey={selected ? operationKey(selected) : null}
                      onSelect={(view) => navigate({ opUid: operationKey(view) }, 'replace')}
                    />
                  ) : (
                    <div className="empty">
                      <IconInfo size={20} />
                      <div className="empty__title">
                        {waiting ? 'Расчёт ещё идёт' : 'Маршрут не сформирован'}
                      </div>
                      <p className="empty__text">
                        {waiting
                          ? 'Операции появятся после завершения расчёта.'
                          : 'Посмотрите замечания расчёта и вкладку «Прогноз».'}
                      </p>
                    </div>
                  )}
                </div>

                {result?.issues.length ? (
                  <div className="card">
                    <div className="card__head">
                      <h2 className="card__title">Замечания расчёта</h2>
                      <span className="spacer" />
                      <span className="small muted">{result.issues.length}</span>
                    </div>
                    <div className="card__body">
                      <div className="issue-list">
                        {result.issues.map((issue, index) => (
                          <div key={`${issue.code}-${index}`} className="issue">
                            <span className="issue__rail" aria-hidden="true" />
                            <div>
                              <div className="issue__head">
                                <span className="issue__code">{issue.code}</span>
                                {issue.operation_number ? (
                                  <span className="chip">оп. {issue.operation_number}</span>
                                ) : null}
                                <SourceLink runId={run.run_id} source={issue.source} />
                              </div>
                              <div className="issue__msg">{issue.message}</div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  </div>
                ) : null}
              </div>

              <div className="workspace__aside">
                <OperationPanel
                  runId={run.run_id}
                  view={selected}
                  issues={result?.issues ?? []}
                  onOpenDocument={openDocument}
                />
              </div>
            </div>
          ) : null}

          {screen.view === 'forecast' ? <ForecastView forecast={result?.forecast ?? null} mode={run.mode} /> : null}

          {screen.view === 'documents' ? (
            <DocumentsView
              runId={run.run_id}
              documents={documents}
              operationsCount={operations.length}
            />
          ) : null}

          {screen.view === 'comparison' ? (
            comparison ? (
              <ComparisonView
                comparison={comparison}
                runId={run.run_id}
                onOpenRun={openRun}
                onSelectOperation={(opUid) => {
                  navigate({ view: 'route', opUid }, 'push');
                }}
              />
            ) : (
              <StateBlock
                title={loading ? 'Сравнение загружается' : 'Сравнение недоступно'}
                text={
                  error ??
                  'Для этого запуска нет родительской версии либо дочерний расчёт ещё не завершён.'
                }
                actions={
                  run.parent_run_id ? (
                    <button
                      type="button"
                      className="btn btn--secondary"
                      onClick={() => openRun(run.parent_run_id as string)}
                    >
                      Открыть родительский расчёт
                    </button>
                  ) : undefined
                }
              />
            )
          ) : null}

          {screen.view === 'rules' ? <RulesView runId={run.run_id} /> : null}

          <footer className="row small muted" style={{ paddingTop: 8 }}>
            <span>
              Запуск <span className="mono">{run.run_id}</span>
            </span>
            <span className="spacer" />
            <span>
              <IconArrowRight size={12} /> Ссылка восстанавливает экран после перезапуска
            </span>
          </footer>
        </div>

        {historyOpen ? (
          <HistoryPanel
            activeRunId={run.run_id}
            onOpen={openRun}
            onClose={() => setHistoryOpen(false)}
          />
        ) : null}

        {changeOpen ? (
          <ChangeDialog
            parent={run}
            onClose={() => setChangeOpen(false)}
            onCreated={(child) => {
              setChangeOpen(false);
              notify({
                tone: 'ok',
                title: 'Пересчёт запущен',
                text: `Дочерний расчёт ${child.run_id.slice(0, 8)} · ${child.part_id}`,
              });
              navigate({ runId: child.run_id, view: 'comparison', opUid: null });
            }}
          />
        ) : null}
      </div>
    );
  })();

  return (
    <>
      <header className="topbar">
        <button
          type="button"
          className="brand"
          onClick={() => navigate({ runId: null, view: 'route', opUid: null })}
          aria-label="Т1 · на главный экран"
        >
          <span className="brand__mark" aria-hidden="true">
            Т1
          </span>
          <span className="brand__text">
            <span className="brand__title">Рабочее место технолога</span>
            <span className="brand__sub">ЧПУ · команда 4</span>
          </span>
        </button>
        <span className="topbar__spacer" />
        <div className="topbar__meta">
          {run ? <span className="mono small">{shortId(run.run_id)}</span> : <span>Локальный стенд</span>}
        </div>
        <div className="topbar__actions">
          <button type="button" className="btn btn--ghost" onClick={() => setHistoryOpen(true)}>
            <IconHistory size={15} /> История
          </button>
        </div>
      </header>
      {body}
      {historyOpen && !screen.runId ? (
        <HistoryPanel
          activeRunId={null}
          onOpen={openRun}
          onClose={() => setHistoryOpen(false)}
        />
      ) : null}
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
