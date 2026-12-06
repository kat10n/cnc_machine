import { FileLink } from '../../components/FilePreview';
import type { OperationView, RunResult } from '../../api/types';
import { artifactUrl } from '../../api/client';
import { IconArrowRight, IconDoc, IconMachine } from '../../components/Icons';
import { documentTitle } from '../../lib/documents';
import { withUnit } from '../../lib/format';
import { operationKey } from './RouteTable';
import { statusLabel } from '../../components/StatusBadge';
import { DownloadAll } from '../documents/DownloadAll';

interface Props {
  result: RunResult;
  selected: OperationView | null;
  names: Map<string, string> | null;
  machines: Map<string, boolean> | null;
  onSelect: (v: OperationView) => void;
  onDetail: () => void;
  onDocuments: () => void;
}
export function RouteBoard({
  result,
  selected,
  names,
  machines,
  onSelect,
  onDetail,
  onDocuments,
}: Props) {
  const ops = result.operations;
  const index = selected ? ops.indexOf(selected) : -1;
  const name = (v: OperationView) =>
    names?.get(v.operation.operation_code) ||
    v.transitions[0]?.description.split('. ')[0] ||
    v.operation.operation_code;
  const routeDocuments = result.documents.filter(
    (doc) => doc.kind === 'route_card' || (selected && doc.operation_numbers.includes(selected.operation.number)),
  );
  const stations = [...new Set(ops.map(({ operation }) => operation.workstation_id))];
  const machineCount =
    machines && stations.length && stations.every((id) => machines.has(id))
      ? stations.filter((id) => machines.get(id)).length
      : null;
  const times = ops.map(({ operation }) => operation.piece_min);
  const pieceTime =
    result.run.status === 'completed' &&
    times.length &&
    times.every((time): time is number => typeof time === 'number' && Number.isFinite(time))
      ? times.reduce((total, time) => total + time, 0)
      : null;
  return (
    <div className="route-board">
      <section className="readouts" aria-label="Сводка маршрута">
        <div title="Время всех операций на одну деталь без подготовки партии и ожидания.">
          <span>Время на деталь</span>
          <strong>
            {pieceTime === null
              ? '—'
              : <>{pieceTime.toLocaleString('ru-RU', { maximumFractionDigits: 2 })} <em>мин</em></>}
          </strong>
        </div>
        <div title="Количество разных станков, назначенных на операции маршрута">
          <span>Станки</span>
          <strong>{machineCount ?? '—'}</strong>
        </div>
        <div>
          <span>Статус маршрута</span>
          <strong className={'readout-status ' + result.run.status}>
            <i aria-hidden="true" />
            {result.run.status === 'completed' ? 'Маршрут готов' : statusLabel(result.run.status)}
          </strong>
        </div>
      </section>
      {ops.length > 0 && (
        <section className="board-block">
          <header className="block-head">
            <h2>Маршрут изготовления</h2>
            <div className="sequence-nav">
              <span>
                {index + 1} / {ops.length}
              </span>
              <button
                aria-label="Предыдущая операция"
                disabled={index <= 0}
                onClick={() => onSelect(ops[index - 1]!)}
              >
                ←
              </button>
              <button
                aria-label="Следующая операция"
                disabled={index >= ops.length - 1}
                onClick={() => onSelect(ops[index + 1]!)}
              >
                →
              </button>
            </div>
          </header>
          <div className="route-picker">
            <select
              aria-label="Выбрать операцию маршрута"
              value={selected ? operationKey(selected) : ''}
              onChange={(event) => {
                const operation = ops.find((item) => operationKey(item) === event.target.value);
                if (operation) onSelect(operation);
              }}
            >
              {ops.map((item) => (
                <option key={operationKey(item)} value={operationKey(item)}>
                  {item.operation.number} · {name(item)}
                </option>
              ))}
            </select>
            {selected && <span className="route-station"><IconMachine size={16} /> {selected.operation.workstation_id}</span>}
          </div>
          {selected && (
            <div className="selected-op">
              <span>Время операции <b>{withUnit(selected.operation.piece_min, 'мин')}</b></span>
              <button className="technical-link" onClick={onDetail} aria-label={`Переходы и контроль операции ${selected.operation.number}`}>
                Переходы и контроль <IconArrowRight size={18} />
              </button>
            </div>
          )}
        </section>
      )}
      {result.documents.length > 0 && (
        <section className="board-block outputs">
          <header className="block-head">
            <h2>Выходные документы</h2>
            <div className="output-actions">
              <button className="technical-link" onClick={onDocuments}>
                Все документы <IconArrowRight size={18} />
              </button>
              <DownloadAll runId={result.run.run_id} />
            </div>
          </header>
          <div className="route-documents">
            {routeDocuments.map(doc => (
              <FileLink key={doc.artifact_id} href={artifactUrl(result.run.run_id, doc.artifact_id)}>
                <IconDoc size={21} />
                <span>{documentTitle(doc.kind, doc.section)}{doc.kind !== 'route_card' && ` · ${doc.operation_numbers.join(', ')}`}</span>
                <span className="file-format">{doc.artifact_id.split('.').pop()?.toUpperCase()}</span>
                <IconArrowRight size={19} />
              </FileLink>
            ))}
          </div>
          {result.sketch_issues?.map(issue => (
            <p key={issue.code + issue.operation_number} className="small">{issue.message}</p>
          ))}
        </section>
      )}
    </div>
  );
}
