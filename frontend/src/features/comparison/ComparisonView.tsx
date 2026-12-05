import { useEffect, useState } from 'react';
import type { Comparison, OperationView } from '../../api/types';
import { SourceLink } from '../../components/SourceLink';
import { api, artifactUrl } from '../../api/client';

interface Props {
  comparison: Comparison;
  runId: string;
  onOpenRun: (id: string, op?: string) => void;
}
function fields(row: OperationView | null): Map<string, string> {
  const entries = new Map<string, string>();
  if (!row) return entries;
  const op = row.operation;
  entries.set('Рабочее место', op.workstation_id);
  entries.set('Установ', op.setup);
  entries.set('Элементы', op.feature_ids.join(', '));
  if (op.piece_min !== null) entries.set('Время на деталь', op.piece_min + ' мин');
  if (op.setup_min_per_batch !== null)
    entries.set('Подготовка партии', op.setup_min_per_batch + ' мин');
  for (const [index, t] of row.transitions.entries()) {
    const key = 'Переход ' + (index + 1) + ' · ';
    entries.set(key + 'содержание', t.description);
    for (const [name, value] of [
      ['инструмент', t.tool_id],
      ['приспособление', t.fixture_id],
      ['оправка', t.holder_id],
      ['режим', t.mode_id],
      ['подача', t.feed_mm_min === null ? null : t.feed_mm_min + ' мм/мин'],
      ['обороты', t.spindle_rpm === null ? null : t.spindle_rpm + ' об/мин'],
      ['глубина', t.depth_mm === null ? null : t.depth_mm + ' мм'],
    ] as const)
      if (value != null) entries.set(key + name, value);
  }
  for (const check of row.inspections) {
    entries.set(
      check.requirement_id + ' · контроль',
      [check.lower ?? '—', check.upper ?? '—', check.unit, check.instrument_id, check.method]
        .filter((v) => v != null)
        .join(' · '),
    );
  }
  return entries;
}
export function ComparisonView({ comparison: c, runId, onOpenRun }: Props) {
  const blocked = c.after_status === 'blocked' || c.after_status === 'needs_engineer';
  const [previous, setPrevious] = useState<OperationView[]>([]);
  useEffect(() => {
    setPrevious([]);
    if (!blocked) return;
    const abort = new AbortController();
    api
      .getResult(c.before_run_id, abort.signal)
      .then((r) => {
        if (!abort.signal.aborted) setPrevious(r.operations);
      })
      .catch(() => {});
    return () => abort.abort();
  }, [blocked, c.before_run_id]);
  return (
    <div className="diff-board">
      <section className="board-block">
        <header className="block-head">
          <h2>Изменения операций и станков</h2>
        </header>
        <div className="diff-conditions">
          {Object.entries(c.availability_changes).map(([id, on]) => (
            <span key={id}>
              {id} · {on ? 'по справочнику' : 'исключён'}
            </span>
          ))}
        </div>
        {(c.changes.length > 0 || (blocked && c.issues.length > 0)) && (
          <div className="table-wrap">
            <table className="diff-table">
              <thead>
                <tr>
                  <th>Операция / параметр</th>
                  <th>Было</th>
                  <th>Стало</th>
                </tr>
              </thead>
              <tbody>
                {c.changes.flatMap((change) => {
                  const row = change.after ?? change.before!;
                  const before = fields(change.before),
                    after = fields(change.after);
                  const keys = Array.from(new Set([...before.keys(), ...after.keys()]));
                  const modified = keys.filter((key) => before.get(key) !== after.get(key));
                  const rows =
                    change.kind === 'changed'
                      ? modified.length
                        ? modified
                        : ['Обоснование']
                      : ['Рабочее место'];
                  return rows.map((key, i) => (
                    <tr key={change.op_uid + '-' + key}>
                      <td>
                        <button
                          className="technical-link"
                          onClick={() =>
                            onOpenRun(change.after ? runId : c.before_run_id, change.op_uid)
                          }
                        >
                          Оп. {row.operation.number} ↗
                        </button>
                        <small>{key}</small>
                        {i === 0 && (
                          <details>
                            <summary>Основание и карты</summary>
                            <p>{change.reason}</p>
                            {[
                              { view: change.before, id: c.before_run_id, label: 'Исходная' },
                              { view: change.after, id: runId, label: 'Новая' },
                            ].map((x) => {
                              const doc = x.view?.documents.find((d) =>
                                d.operation_numbers.includes(x.view!.operation.number),
                              );
                              return doc ? (
                                <a key={x.id} href={artifactUrl(x.id, doc.artifact_id)}>
                                  {x.label} ОК {x.view?.operation.number} ↗
                                </a>
                              ) : null;
                            })}
                          </details>
                        )}
                      </td>
                      <td>
                        {key === 'Обоснование'
                          ? change.before?.operation.rationale
                          : (before.get(key) ?? '—')}
                      </td>
                      <td>
                        {key === 'Обоснование'
                          ? change.after?.operation.rationale
                          : (after.get(key) ?? '—')}
                      </td>
                    </tr>
                  ));
                })}
                {blocked &&
                  c.issues.map((issue, i) => {
                    const match = previous.filter((v) =>
                      issue.op_uid
                        ? v.operation.op_uid === issue.op_uid
                        : issue.operation_number
                          ? v.operation.number === issue.operation_number
                          : issue.source.file_id === 'A05_02' &&
                            issue.source.locator === v.operation.operation_code,
                    );
                    return (
                      <tr key={'issue' + i}>
                        <td>
                          {match.length
                            ? match.map((v) => 'Оп. ' + v.operation.number).join(', ')
                            : (issue.operation_number ?? issue.source.locator)}
                          <details>
                            <summary>Причина</summary>
                            <p>{issue.message}</p>
                            <SourceLink runId={runId} source={issue.source} />
                          </details>
                        </td>
                        <td>
                          {Array.from(new Set(match.map((v) => v.operation.workstation_id))).join(
                            ', ',
                          ) || '—'}
                        </td>
                        <td>
                          <b className="hold-label">
                            {c.after_status === 'blocked' ? 'Заблокировано' : 'Требует решения'}
                          </b>
                        </td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          </div>
        )}
        {!c.changes.length && !blocked && (
          <p className="diff-empty">
            {c.before_status === 'completed' && c.after_status === 'completed'
              ? 'Назначения и карты совпадают с исходным расчётом.'
              : 'Пара завершённых маршрутов для сравнения отсутствует.'}
          </p>
        )}
      </section>
      <div className="diff-links">
        <button className="change-button" onClick={() => onOpenRun(c.before_run_id)}>
          Исходный маршрут ↗
        </button>
        <button className="change-button" onClick={() => onOpenRun(runId)}>
          {blocked ? 'Замечания расчёта' : 'Текущий маршрут'} ↗
        </button>
      </div>
    </div>
  );
}
