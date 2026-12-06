import { FileLink } from '../../components/FilePreview';
import { useEffect, useState } from 'react';
import type { Comparison, OperationView } from '../../api/types';
import { SourceLink } from '../../components/SourceLink';
import { api, artifactUrl } from '../../api/client';

interface Props {
  comparison: Comparison;
  runId: string;
  onOpenRun: (id: string, op?: string) => void;
}

export function ComparisonView({ comparison: c, runId, onOpenRun }: Props) {
  const blocked = c.after_status === 'blocked' || c.after_status === 'needs_engineer';
  const assignments = c.changes.filter(
    ({ before, after }) => before?.operation.workstation_id !== after?.operation.workstation_id,
  );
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
          <h2>Изменения по станкам</h2>
        </header>
        <div className="diff-conditions">
          {Object.entries(c.availability_changes).map(([id, on]) => (
            <span key={id}>
              {id} · {on ? 'по справочнику' : 'исключён'}
            </span>
          ))}
        </div>
        {(assignments.length > 0 || (blocked && c.issues.length > 0)) && (
          <div className="table-wrap">
            <table className="diff-table">
              <thead>
                <tr>
                  <th>Операция</th>
                  <th>Было</th>
                  <th>Стало</th>
                </tr>
              </thead>
              <tbody>
                {assignments.map((change) => {
                  const op = (change.after ?? change.before)!.operation;
                  return (
                    <tr key={change.op_uid}>
                      <td>
                        <button
                          className="technical-link"
                          onClick={() => onOpenRun(change.after ? runId : c.before_run_id, change.op_uid)}
                        >
                          Оп. {op.number} ↗
                        </button>
                        <details>
                          <summary>Основание и карты</summary>
                          <p>{change.reason}</p>
                          {[
                            { view: change.before, id: c.before_run_id, label: 'Исходная' },
                            { view: change.after, id: runId, label: 'Новая' },
                          ].map(({ view, id, label }) => {
                            const doc = view?.documents.find((d) =>
                              d.operation_numbers.includes(view.operation.number),
                            );
                            return doc && (
                              <FileLink key={id} href={artifactUrl(id, doc.artifact_id)}>
                                {label} ОК {view?.operation.number} ↗
                              </FileLink>
                            );
                          })}
                        </details>
                      </td>
                      <td>{change.before?.operation.workstation_id ?? '—'}</td>
                      <td>{change.after?.operation.workstation_id ?? '—'}</td>
                    </tr>
                  );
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
        {!assignments.length && !blocked && (
          <p className="diff-empty">
            {c.before_status === 'completed' && c.after_status === 'completed'
              ? 'Назначения станков сохранились.'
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
