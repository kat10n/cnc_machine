import { useEffect, useRef } from 'react';
import type { OperationView, RunResult } from '../../api/types';
import { artifactUrl } from '../../api/client';
import { IconArrowRight, IconDownload } from '../../components/Icons';
import { DOCUMENT_SHORT, documentTitle, sharedDocument } from '../../lib/documents';
import { operationKey } from './RouteTable';
import { statusLabel } from '../../components/StatusBadge';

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
  const track = useRef<HTMLDivElement>(null);
  const ops = result.operations;
  const index = selected ? ops.indexOf(selected) : -1;
  useEffect(() => {
    const el = track.current?.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (el && track.current) {
      const list = track.current,
        left = el.offsetLeft;
      if (left < list.scrollLeft) list.scrollLeft = left;
      else if (left + el.offsetWidth > list.scrollLeft + list.clientWidth)
        list.scrollLeft = left + el.offsetWidth - list.clientWidth;
    }
  }, [index]);
  const name = (v: OperationView) =>
    names?.get(v.operation.operation_code) ||
    v.transitions[0]?.description.split('. ')[0] ||
    v.operation.operation_code;
  const selectedIds = new Set(selected?.documents.map(d => d.artifact_id));
  const otherOperations = 'Карты остальных операций';
  const groups = [
    { name: 'На деталь', docs: result.documents.filter(sharedDocument) },
    { name: `Для операции ${selected?.operation.number ?? ''}`,
      docs: result.documents.filter(d => !sharedDocument(d) && selectedIds.has(d.artifact_id)) },
    { name: otherOperations,
      docs: result.documents.filter(d => !sharedDocument(d) && !selectedIds.has(d.artifact_id)) },
  ];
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
          <span>Время по маршруту</span>
          <strong>
            {pieceTime === null
              ? '—'
              : pieceTime.toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' мин'}
          </strong>
        </div>
        <div title="Количество разных станков, назначенных на операции маршрута">
          <span>Станки</span>
          <strong>{machineCount ?? '—'}</strong>
        </div>
        <div>
          <span>Статус</span>
          <strong className={'readout-status ' + result.run.status}>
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
          <div className="sequence" ref={track} aria-label="Последовательность операций">
            {ops.map((v) => (
              <button
                key={operationKey(v)}
                className="op-tile"
                aria-pressed={v === selected}
                onClick={() => onSelect(v)}
              >
                <small>ОП. {v.operation.number}</small>
                <strong>{name(v)}</strong>
                <span>
                  <i />
                  {v.operation.workstation_id}
                </span>
              </button>
            ))}
          </div>
          {selected && (
            <div className="selected-op">
              <div className="selected-head">
                <span className="op-index">{selected.operation.number}</span>
                <h3>{name(selected)}</h3>
              </div>
              <p>{selected.transitions[0]?.description || selected.operation.setup}</p>
              <button className="technical-link" onClick={onDetail}>
                Переходы, режимы и контроль <IconArrowRight size={15} />
              </button>
            </div>
          )}
        </section>
      )}
      {result.documents.length > 0 && (
        <section className="board-block outputs">
          <header className="block-head">
            <h2>Выходные документы</h2>
            <button className="technical-link" onClick={onDocuments}>
              Все {result.documents.length} <IconArrowRight size={14} />
            </button>
          </header>
          {groups.filter(group => group.docs.length > 0).map(group => (
            <div className="output-group" key={group.name}>
              <h3>{group.name}</h3>
              <div className="document-pills">
                {group.docs.map(doc => (
                  <a key={doc.artifact_id} href={artifactUrl(result.run.run_id, doc.artifact_id)}
                     title={documentTitle(doc.kind, doc.section)}
                     className={doc.kind === 'route_card' ? 'route-download' : undefined}>
                    <IconDownload size={15} />
                    {group.name === otherOperations ? DOCUMENT_SHORT[doc.kind] : documentTitle(doc.kind, doc.section)}
                    {!sharedDocument(doc) && ` · ${doc.operation_numbers.join(', ')}`}
                    <small>{doc.artifact_id.split('.').pop()?.toUpperCase()}</small>
                  </a>
                ))}
              </div>
            </div>
          ))}
          {result.sketch_issues?.map(issue => (
            <p key={issue.code + issue.operation_number} className="small">{issue.message}</p>
          ))}
        </section>
      )}
    </div>
  );
}
