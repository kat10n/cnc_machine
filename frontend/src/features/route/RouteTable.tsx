import type { Issue, OperationView } from '../../api/types';
import { text } from '../../lib/format';
import { IconAlert } from '../../components/Icons';

interface Props {
  operations: OperationView[];
  issues: Issue[];
  selectedKey: string | null;
  onSelect: (view: OperationView) => void;
}

/**
 * Печатный номер операции (`number`) с ведущими нулями изменяется при вставке,
 * поэтому выбор и ссылки держатся на устойчивом `op_uid`.
 */
export function operationKey(view: OperationView): string {
  return view.operation.op_uid ?? `n:${view.operation.number}`;
}

export function issuesForOperation(issues: Issue[], view: OperationView): Issue[] {
  return issues.filter(
    (issue) =>
      (issue.op_uid && issue.op_uid === view.operation.op_uid) ||
      (issue.operation_number && issue.operation_number === view.operation.number),
  );
}

export function RouteTable({ operations, issues, selectedKey, onSelect }: Props) {
  if (!operations.length) {
    return (
      <div className="empty">
        <div className="empty__title">Маршрут пуст</div>
        <p className="empty__text">
          В ответе запуска нет операций. Откройте вкладку «Прогноз» или проверьте замечания расчёта.
        </p>
      </div>
    );
  }

  return (
    <div className="table-wrap">
      <table className="table" aria-label="Маршрут обработки детали">
        <thead>
          <tr>
            <th scope="col" style={{ width: 64 }}>
              №
            </th>
            <th scope="col" style={{ width: 96 }}>
              Код
            </th>
            <th scope="col">Рабочее место</th>
            <th scope="col">Элементы</th>
            <th scope="col" style={{ width: 44 }}>
              <span className="sr-only">Замечания</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {operations.map((view) => {
            const key = operationKey(view);
            const selected = key === selectedKey;
            const warnings = issuesForOperation(issues, view);
            return (
              <tr
                key={key}
                className={`row--clickable${selected ? ' row--selected' : ''}`}
                aria-selected={selected}
                tabIndex={0}
                onClick={() => onSelect(view)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onSelect(view);
                  }
                }}
              >
                <td className="cell-num">{view.operation.number}</td>
                <td className="cell-code">{view.operation.operation_code}</td>
                <td>
                  <span className="cell-station">
                    <span className="chip chip--accent">{view.operation.workstation_id}</span>
                    <span className="small muted">{text(view.operation.setup)}</span>
                  </span>
                </td>
                <td>
                  <span className="chips">
                    {view.operation.feature_ids.length ? (
                      view.operation.feature_ids.map((feature) => (
                        <span key={feature} className="chip">
                          {feature}
                        </span>
                      ))
                    ) : (
                      <span className="muted">—</span>
                    )}
                  </span>
                </td>
                <td>
                  {warnings.length ? (
                    <span
                      className="badge badge--warn"
                      title={warnings.map((w) => `${w.code}: ${w.message}`).join('\n')}
                    >
                      <IconAlert size={12} />
                    </span>
                  ) : null}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
