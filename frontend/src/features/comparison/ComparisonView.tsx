import type { Comparison, Issue, OperationChange, RunStatus } from '../../api/types';
import { shortId, text } from '../../lib/format';
import { StatusBadge } from '../../components/StatusBadge';
import { SourceLink } from '../../components/SourceLink';
import { EmptyState, StateBlock } from '../../components/States';
import { IconAlert, IconArrowRight, IconCheck } from '../../components/Icons';

interface Props {
  comparison: Comparison;
  runId: string;
  onOpenRun: (runId: string) => void;
  onSelectOperation: (opUid: string) => void;
}

function stationOf(change: OperationChange): { before: string | null; after: string | null } {
  return {
    before: change.before?.operation.workstation_id ?? null,
    after: change.after?.operation.workstation_id ?? null,
  };
}

function sortChanges(changes: OperationChange[]): OperationChange[] {
  const weight = (change: OperationChange) => {
    const { before, after } = stationOf(change);
    if (change.kind !== 'changed') return 0;
    return before !== after ? 1 : 2;
  };
  return [...changes].sort((a, b) => weight(a) - weight(b));
}

function Availability({ changes }: { changes: Record<string, boolean> }) {
  const entries = Object.entries(changes);
  if (!entries.length) return <span className="muted">изменение доступности не передано</span>;
  return (
    <span className="chips">
      {entries.map(([machine, available]) => (
        <span
          key={machine}
          className={`badge ${available ? 'badge--ok' : 'badge--danger'}`}
          title={available ? 'Доступен по A05' : 'Исключён изменением цеха'}
        >
          {machine}: {available ? 'доступен' : 'исключён'}
        </span>
      ))}
    </span>
  );
}

function IssuesBlock({ issues, runId }: { issues: Issue[]; runId: string }) {
  if (!issues.length) return null;
  return (
    <div className="issue-list">
      {issues.map((issue, index) => (
        <div
          key={`${issue.code}-${issue.op_uid ?? index}`}
          className={`issue${issue.code.includes('BLOCK') ? ' issue--danger' : ''}`}
        >
          <span className="issue__rail" aria-hidden="true" />
          <div>
            <div className="issue__head">
              <IconAlert size={13} />
              <span className="issue__code">{issue.code}</span>
              {issue.operation_number ? <span className="chip">оп. {issue.operation_number}</span> : null}
              <SourceLink runId={runId} source={issue.source} />
            </div>
            <div className="issue__msg">{issue.message}</div>
            {issue.candidates.length ? (
              <div className="chips" style={{ marginTop: 8 }}>
                {issue.candidates.map((candidate) => (
                  <span
                    key={`${candidate.workstation_id}-${candidate.code}`}
                    className="chip"
                    title={`${candidate.code}: ${candidate.message}`}
                  >
                    {candidate.workstation_id} · {candidate.status}
                  </span>
                ))}
              </div>
            ) : null}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Отображение состояния дочернего расчёта до построения таблицы отличий. */
function statusExplainer(
  status: RunStatus,
  runId: string,
  onOpenRun: (runId: string) => void,
  issues: Issue[],
) {
  if (status === 'blocked') {
    return (
      <StateBlock
        tone="danger"
        title="Новый расчёт заблокирован"
        text="Планировщик не нашёл выполнения при новых условиях. Ниже причины и затронутые операции; прежний комплект остаётся доступен."
        code={issues[0]?.code ?? null}
        actions={
          <button type="button" className="btn btn--secondary" onClick={() => onOpenRun(runId)}>
            Открыть прежний маршрут
          </button>
        }
      />
    );
  }
  if (status === 'needs_engineer') {
    return (
      <StateBlock
        tone="warn"
        title="Требуется решение технолога"
        text="Расчёт остановлен на спорном назначении или источнике. Посмотрите замечание и связанный файл, затем измените вход или подтвердите решение."
        code={issues[0]?.code ?? null}
      />
    );
  }
  if (status === 'failed') {
    return (
      <StateBlock
        tone="danger"
        title="Дочерний расчёт завершился технической ошибкой"
        text="Сравнение недоступно. Ссылка на родительский комплект сохранена."
        actions={
          <button type="button" className="btn btn--secondary" onClick={() => onOpenRun(runId)}>
            Открыть родительский расчёт
          </button>
        }
      />
    );
  }
  return null;
}

export function ComparisonView({ comparison, runId, onOpenRun, onSelectOperation }: Props) {
  const { before_run_id, after_run_id, before_status, after_status, issues } = comparison;

  const explainer = statusExplainer(after_status, before_run_id, onOpenRun, issues);

  const moves = comparison.changes.filter((change) => {
    const { before, after } = stationOf(change);
    return before !== null && after !== null && before !== after;
  }).length;

  if (!comparison.changes.length) {
    return (
      <div className="stack">
        <div className="card">
          <div className="card__body">
            <EmptyState
              title="В маршруте изменений нет"
              text="Все операции сохранили рабочее место, установ и контроль. Переданное изменение доступности показано отдельно."
              action={<Availability changes={comparison.availability_changes} />}
            />
          </div>
        </div>
        {explainer}
        <IssuesBlock issues={issues} runId={runId} />
      </div>
    );
  }

  return (
    <div className="stack">
      <div className="compare-head">
        <div className="compare-side">
          <span className="eyebrow">Было</span>
          <span className="mono">{shortId(before_run_id)}</span>
          <StatusBadge status={before_status} />
        </div>
        <IconArrowRight size={18} className="compare-arrow" />
        <div className="compare-side compare-side--after">
          <span className="eyebrow">Стало</span>
          <span className="mono">{shortId(after_run_id)}</span>
          <StatusBadge status={after_status} />
        </div>
      </div>

      {explainer}

      <div className="card">
        <div className="card__head">
          <h2 className="card__title">Изменение доступности</h2>
          <span className="spacer" />
          <Availability changes={comparison.availability_changes} />
        </div>
        <div className="card__body" style={{ paddingTop: 12 }}>
          <div className="stat-row">
            <div className="stat">
              <span className="stat__label">Отличий</span>
              <span className="stat__value">{comparison.changes.length}</span>
            </div>
            <div className="stat">
              <span className="stat__label">Смена станка</span>
              <span className="stat__value">{moves}</span>
            </div>
            <div className="stat">
              <span className="stat__label">Добавлено</span>
              <span className="stat__value">
                {comparison.changes.filter((c) => c.kind === 'added').length}
              </span>
            </div>
            <div className="stat">
              <span className="stat__label">Удалено</span>
              <span className="stat__value">
                {comparison.changes.filter((c) => c.kind === 'removed').length}
              </span>
            </div>
          </div>
          <p className="small muted" style={{ marginTop: 12 }}>
            Счётчик «Смена станка» учитывает только пары с разными рабочими местами. Часть строк
            меняет причину или кандидатов без переноса операции.
          </p>
        </div>
      </div>

      <div className="card">
        <div className="card__head">
          <h2 className="card__title">Операции</h2>
        </div>
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col" style={{ width: 120 }}>
                  Операция
                </th>
                <th scope="col" style={{ width: 150 }}>
                  Было
                </th>
                <th scope="col" style={{ width: 150 }}>
                  Стало
                </th>
                <th scope="col">Причина</th>
                <th scope="col" style={{ width: 110 }}>
                  Карты
                </th>
              </tr>
            </thead>
            <tbody>
              {sortChanges(comparison.changes).map((change) => {
                const { before, after } = stationOf(change);
                const number =
                  change.after?.operation.number ?? change.before?.operation.number ?? '—';
                const code =
                  change.after?.operation.operation_code ??
                  change.before?.operation.operation_code ??
                  '—';
                const docs = change.after?.documents ?? change.before?.documents ?? [];
                const kindLabel =
                  change.kind === 'added' ? 'Добавлено' : change.kind === 'removed' ? 'Удалено' : 'Изменено';
                return (
                  <tr key={change.op_uid}>
                    <td>
                      <div className="cell-num">{number}</div>
                      <div className="cell-code">{code}</div>
                      <span className={`diff-kind diff-kind--${change.kind}`}>{kindLabel}</span>
                    </td>
                    <td>
                      {change.before ? (
                        <span className={after && before !== after ? 'before' : ''}>
                          <span className="chip">{before}</span>
                        </span>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td>
                      {change.after ? (
                        <span className="after">
                          <span className="chip chip--accent">{after}</span>
                        </span>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td className="small">{change.reason}</td>
                    <td>
                      {docs.length ? (
                        <button
                          type="button"
                          className="btn btn--quiet"
                          onClick={() => onSelectOperation(change.op_uid)}
                        >
                          Открыть
                        </button>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {issues.length ? (
        <div className="card">
          <div className="card__head">
            <h2 className="card__title">Замечания расчёта</h2>
          </div>
          <div className="card__body">
            <IssuesBlock issues={issues} runId={runId} />
          </div>
        </div>
      ) : null}

      <div className="row">
        <button type="button" className="btn btn--secondary" onClick={() => onOpenRun(before_run_id)}>
          <IconCheck size={14} /> Открыть прежнюю версию
        </button>
        <button type="button" className="btn btn--secondary" onClick={() => onOpenRun(after_run_id)}>
          Открыть текущую версию
        </button>
        <span className="small muted">
          {text(before_run_id) === text(after_run_id) ? 'Версии совпадают' : 'Обе версии доступны по ссылке'}
        </span>
      </div>
    </div>
  );
}
