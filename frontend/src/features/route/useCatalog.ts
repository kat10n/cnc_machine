import { useEffect, useState } from 'react';
import { csvParseRows } from 'd3-dsv';
import { sourceUrl } from '../../api/client';

type Row = Record<string, string | undefined>;

export function operationName(row: Row) {
  return row.operation_name;
}

export function isMachine(row: Row) {
  const kind = row.equipment_type?.toLowerCase().trim();
  if (!kind) return undefined;
  if (/станок|станк|обрабатывающ[а-яё]*\s+центр/u.test(kind)) return true;
  if (/контрол|перемещ|транспорт|измеритель|верстак/u.test(kind)) return false;
  if (Number(row.max_spindle_rpm?.replace(',', '.')) > 0) return true;
  return undefined;
}

export function useCatalog<T>(
  runId: string | undefined,
  fileId: string,
  key: string,
  valueOf: (row: Row) => T | undefined,
) {
  const [data, setData] = useState<{ runId: string; rows: Map<string, T> } | null>(null);
  useEffect(() => {
    if (!runId) return;
    const controller = new AbortController();
    fetch(sourceUrl(runId, fileId), { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) return;
        const [headers, ...rows] = csvParseRows((await response.text()).replace(/^\uFEFF/, ''));
        if (!headers?.includes(key) || controller.signal.aborted) return;
        const result = new Map<string, T>();
        for (const fields of rows) {
          const row: Row = Object.fromEntries(headers.map((name, index) => [name, fields[index]]));
          const id = row[key]?.trim();
          const value = valueOf(row);
          if (id && value !== undefined) result.set(id, value);
        }
        setData({ runId, rows: result });
      })
      .catch(() => {});
    return () => controller.abort();
  }, [runId, fileId, key, valueOf]);
  return data && data.runId === runId ? data.rows : null;
}
