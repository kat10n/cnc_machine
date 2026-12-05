import { artifactUrl } from '../../api/client';
import type { Issue, OperationView, Requirement } from '../../api/types';
import { formatLimits, text, withUnit } from '../../lib/format';
import { documentTitle, DOCUMENT_SHORT } from '../../lib/documents';
import { IconAlert, IconCheck, IconDownload, IconInfo, IconMachine } from '../../components/Icons';
import { SourceLink, SourceList } from '../../components/SourceLink';
import { issuesForOperation } from './RouteTable';

interface Props {
  runId: string;
  view: OperationView | null;
  issues: Issue[];
  onOpenDocument: (artifactId: string) => void;
}

function inspectionFor(view: OperationView, requirement: Requirement) {
  return view.inspections.find((check) => check.requirement_id === requirement.requirement_id) ?? null;
}

export function OperationPanel({ runId, view, issues, onOpenDocument }: Props) {
  if (!view) {
    return (
      <aside className="panel" aria-label="Выбранная операция">
        <div className="empty">
          <IconInfo size={20} />
          <div className="empty__title">Операция не выбрана</div>
          <p className="empty__text">
            Выберите строку маршрута слева — здесь появятся станок, обоснование, переходы и контроль.
          </p>
        </div>
      </aside>
    );
  }

  const { operation } = view;
  const warnings = issuesForOperation(issues, view);

  return (
    <aside className="panel" aria-label={`Операция ${operation.number}`}>
      <header className="panel__head">
        <div className="stack--tight" style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div className="panel__title">
            <span className="mono muted">{operation.number}</span>
            <span>{operation.operation_code}</span>
          </div>
          <div className="row" style={{ gap: 8 }}>
            <span className="chip chip--accent">
              <IconMachine size={11} /> {operation.workstation_id}
            </span>
            <span className="small muted">Установ {text(operation.setup)}</span>
          </div>
        </div>
      </header>

      <div className="panel__body">
        {warnings.length ? (
          <div className="section">
            <div className="issue-list">
              {warnings.map((issue) => (
                <div key={issue.code + issue.message} className="issue issue--danger">
                  <span className="issue__rail" aria-hidden="true" />
                  <div>
                    <div className="issue__head">
                      <IconAlert size={13} />
                      <span className="issue__code">{issue.code}</span>
                      <SourceLink runId={runId} source={issue.source} />
                    </div>
                    <div className="issue__msg">{issue.message}</div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}

        <section className="section">
          <h3 className="section__title">Назначение</h3>
          <div className="kv">
            <span className="kv__key">Рабочее место</span>
            <span className="kv__value">
              <span className="mono">{operation.workstation_id}</span>
            </span>

            <span className="kv__key">Установ</span>
            <span className="kv__value">{text(operation.setup)}</span>

            <span className="kv__key">Подготовка партии</span>
            <span className="kv__value">{withUnit(operation.setup_min_per_batch, 'мин')}</span>

            <span className="kv__key">Штучное время</span>
            <span className="kv__value">{withUnit(operation.piece_min, 'мин')}</span>

            <span className="kv__key">Предшествуют</span>
            <span className="kv__value">
              {operation.depends_on.length ? (
                <span className="chips">
                  {operation.depends_on.map((number) => (
                    <span key={number} className="chip">
                      {number}
                    </span>
                  ))}
                </span>
              ) : (
                <span className="muted">—</span>
              )}
            </span>

            <span className="kv__key">Элементы</span>
            <span className="kv__value">
              {operation.feature_ids.length ? (
                <span className="chips">
                  {operation.feature_ids.map((feature) => (
                    <span key={feature} className="chip">
                      {feature}
                    </span>
                  ))}
                </span>
              ) : (
                <span className="muted">—</span>
              )}
            </span>
          </div>

          <div style={{ marginTop: 12 }}>
            <p className="rationale">{operation.rationale}</p>
            <div style={{ marginTop: 8 }}>
              <SourceList runId={runId} sources={operation.sources} />
            </div>
          </div>
        </section>

        {operation.candidates.length ? (
          <section className="section">
            <h3 className="section__title">Кандидаты станков</h3>
            {operation.candidates.map((candidate) => (
              <div
                key={`${candidate.workstation_id}:${candidate.status}`}
                className={`candidate${candidate.status === 'selected' ? ' candidate--selected' : ''}${
                  candidate.status === 'rejected' ? ' candidate--rejected' : ''
                }`}
              >
                <div className="candidate__head">
                  <span className="chip">{candidate.workstation_id}</span>
                  {candidate.status === 'selected' ? (
                    <span className="badge badge--ok">
                      <IconCheck size={11} /> Выбран
                    </span>
                  ) : candidate.status === 'alternative' ? (
                    <span className="badge badge--neutral">Резерв</span>
                  ) : (
                    <span className="badge badge--danger">Отсеян</span>
                  )}
                  <span className="spacer" />
                  <span className="issue__code">{candidate.code}</span>
                </div>
                <div className="candidate__msg">{candidate.message}</div>
                <div className="candidate__msg">
                  <span className="row" style={{ gap: 8 }}>
                    {candidate.risk !== null ? (
                      <span className="risk-mini">риск {candidate.risk.toFixed(3)}</span>
                    ) : null}
                    <SourceLink runId={runId} source={candidate.source} />
                  </span>
                </div>
              </div>
            ))}
          </section>
        ) : null}

        <section className="section">
          <h3 className="section__title">Переходы</h3>
          {view.transitions.length ? (
            <div className="stack--tight" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {view.transitions.map((step) => (
                <div key={step.transition_code} className="req">
                  <div className="req__head">
                    <span className="cell-code">{step.transition_code}</span>
                    <span className="small muted">Установ {text(step.setup)}</span>
                  </div>
                  <div className="small">{step.description}</div>
                  <div className="kv small">
                    <span className="kv__key">Инструмент</span>
                    <span className="kv__value mono">{text(step.tool_id)}</span>
                    <span className="kv__key">Приспособление</span>
                    <span className="kv__value mono">{text(step.fixture_id)}</span>
                    <span className="kv__key">Оправка</span>
                    <span className="kv__value mono">{text(step.holder_id)}</span>
                    <span className="kv__key">Обороты</span>
                    <span className="kv__value mono">{withUnit(step.spindle_rpm, 'об/мин')}</span>
                    <span className="kv__key">Подача</span>
                    <span className="kv__value mono">{withUnit(step.feed_mm_min, 'мм/мин')}</span>
                    <span className="kv__key">Глубина</span>
                    <span className="kv__value mono">{withUnit(step.depth_mm, 'мм')}</span>
                  </div>
                  <SourceList runId={runId} sources={step.sources} />
                </div>
              ))}
            </div>
          ) : (
            <p className="small muted">Переходы не переданы для этой операции.</p>
          )}
        </section>

        <section className="section">
          <h3 className="section__title">Требования и контроль</h3>
          {view.requirements.length ? (
            view.requirements.map((requirement) => {
              const check = inspectionFor(view, requirement);
              const lower = check?.lower ?? requirement.lower;
              const upper = check?.upper ?? requirement.upper;
              const unit = check?.unit ?? requirement.unit;
              return (
                <div key={requirement.requirement_id} className="req">
                  <div className="req__head">
                    <span className="row" style={{ gap: 6 }}>
                      <span className="cell-code">{requirement.requirement_id}</span>
                      <span className="chip">{requirement.feature_id}</span>
                    </span>
                    <span className="req__limits">{formatLimits(lower, upper, unit)}</span>
                  </div>
                  <div className="req__method">
                    {requirement.parameter}
                    {requirement.instrument_id ? ` · ${requirement.instrument_id}` : ''}
                    {check ? ` · ${check.method}` : ''}
                  </div>
                  {check ? <span className="req__conclusion">{check.conclusion}</span> : null}
                  <div className="row" style={{ gap: 8 }}>
                    <SourceLink runId={runId} source={requirement.source} />
                    {requirement.datum_ids.length ? (
                      <span className="small muted">базы: {requirement.datum_ids.join(', ')}</span>
                    ) : null}
                  </div>
                </div>
              );
            })
          ) : (
            <p className="small muted">Требования к этой операции не привязаны.</p>
          )}
        </section>

        <section className="section">
          <h3 className="section__title">Карты операции</h3>
          {view.documents.length ? (
            <div className="doc-list">
              {view.documents.map((doc) => (
                <button
                  key={doc.artifact_id}
                  type="button"
                  className="doc"
                  onClick={() => onOpenDocument(doc.artifact_id)}
                >
                  <span className="doc__icon" aria-hidden="true">
                    {DOCUMENT_SHORT[doc.kind] ?? 'ДОК'}
                  </span>
                  <span className="doc__body">
                    <span className="doc__title">
                      {documentTitle(doc.kind, doc.section)}
                    </span>
                    <span className="doc__meta">
                      <span>оп. {doc.operation_numbers.join(', ') || '—'}</span>
                    </span>
                  </span>
                  <span className="btn btn--quiet" aria-hidden="true">
                    <IconDownload size={14} />
                  </span>
                </button>
              ))}
            </div>
          ) : (
            <p className="small muted">Для этой операции карт не выпущено.</p>
          )}
        </section>
      </div>
    </aside>
  );
}

export function artifactHref(runId: string, artifactId: string): string {
  return artifactUrl(runId, artifactId);
}
