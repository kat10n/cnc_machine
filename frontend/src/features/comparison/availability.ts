import { csvFormatRows, csvParseRows } from 'd3-dsv';
import { api, MAX_CHANGE_BYTES } from '../../api/client';
import { readCatalogSource, retryCatalogRead } from '../../api/catalog';
import type { RunRecord } from '../../api/types';
import { isMachine } from '../route/useCatalog';

export interface Station {
  id: string;
  model: string;
  machine: boolean;
  catalogAvailable: boolean;
  available: boolean;
}
export interface ChangeRow {
  id: string;
  available: boolean;
  extra: Record<string, string>;
}

function readRows(text: string, required: string[], name: string) {
  const [header, ...rows] = csvParseRows(text.replace(/^\uFEFF/, ''));
  if (!header || !required.every(key => header.includes(key)) || new Set(header).size !== header.length)
    throw new Error(`${name}: нужны столбцы ${required.join(', ')} с уникальными именами.`);
  return rows.filter(row => row.some(cell => cell.trim())).map((row, i) => {
    if (row.length > header.length) throw new Error(`${name}, запись ${i + 1}: лишние поля.`);
    return Object.fromEntries(header.map((key, col) => [key, row[col] ?? ''])) as Record<string, string>;
  });
}

function available(value: string | undefined, name: string) {
  switch (value?.trim().toLowerCase()) {
    case 'yes': return true;
    case 'no': return false;
    default: throw new Error(`${name}: значение available должно быть yes или no.`);
  }
}

function parseChange(text: string, name: string): ChangeRow[] {
  const rows = readRows(text, ['machine_id', 'available'], name);
  if (!rows.length) throw new Error(`${name}: нет строк со станками.`);
  const seen = new Set<string>();
  return rows.map(({machine_id, available: flag, ...extra}, i) => {
    const id = machine_id?.trim();
    if (!id || seen.has(id)) throw new Error(`${name}, запись ${i + 1}: отсутствующий или повторный номер станка.`);
    seen.add(id);
    return {id, available: available(flag, name + ', ' + id), extra};
  });
}

// A05 is the original snapshot. Each child stores its delta in A10_03.
// The newest assignment wins; "yes" restores the original catalog state.
export async function loadStations(run: RunRecord, signal: AbortSignal) {
  const text = await readCatalogSource(run.run_id, 'A05_01', signal);
  const rows = readRows(text, ['machine_id', 'available'], 'Справочник оборудования');
  const overrides = new Map<string, boolean>();
  for (let cursor = run; cursor.parent_run_id;) {
    const parentId = cursor.parent_run_id;
    const [delta, parent] = await Promise.all([
      readCatalogSource(cursor.run_id, 'A10_03', signal),
      retryCatalogRead(attemptSignal => api.getRun(parentId, attemptSignal), signal),
    ]);
    for (const row of parseChange(delta, 'Изменение условий')) {
      if (!overrides.has(row.id)) overrides.set(row.id, row.available);
    }
    cursor = parent;
  }
  const stations = new Map<string, Station>();
  for (const row of rows) {
    const id = row.machine_id!.trim();
    const catalogAvailable = available(row.available, id);
    stations.set(id, {id, model: row.model || '', machine: isMachine(row) === true,
      catalogAvailable, available: catalogAvailable && overrides.get(id) !== false});
  }
  return stations;
}

export async function importChanges(files: File[], stations: Map<string, Station>) {
  const batch = new Map<string, ChangeRow>();
  for (const file of files) {
    if (!file.name.toLowerCase().endsWith('.csv') || file.size > MAX_CHANGE_BYTES)
      throw new Error(`${file.name}: нужен CSV до 64 КиБ.`);
    for (const row of parseChange(await file.text(), file.name)) {
      const station = stations.get(row.id);
      if (!station) throw new Error(`${file.name}: ${row.id} отсутствует в справочнике этого расчёта.`);
      if (row.available && !station.catalogAvailable)
        throw new Error(`${row.id} недоступен в исходном справочнике. CSV может снять только ранее добавленное ограничение.`);
      const previous = batch.get(row.id);
      if (previous && previous.available !== row.available)
        throw new Error(`В файлах указаны разные состояния ${row.id}. Уточните состояние и повторите загрузку.`);
      batch.set(row.id, row);
    }
  }
  return batch;
}

export function makeChangeFile(rows: ChangeRow[]) {
  const extra = [...new Set(rows.flatMap(row => Object.keys(row.extra)))].sort();
  const text = csvFormatRows([
    ['machine_id', 'available', ...extra],
    ...rows.map(row => [row.id, row.available ? 'yes' : 'no', ...extra.map(key => row.extra[key] ?? '')])
  ]) + '\n';
  const file = new File([text], 'availability.csv', {type: 'text/csv;charset=utf-8'});
  if (file.size > MAX_CHANGE_BYTES) throw new Error('Общий файл изменений превышает 64 КиБ.');
  return file;
}
