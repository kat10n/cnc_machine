import { artifactUrl, sourceUrl } from '../../api/client';

export type Point = [number, number, number];
export interface Feature {
  id: string;
  faces: number[];
  kind: string;
  point?: Point;
  axis?: Point;
  size?: number[];
  diameter?: number;
  depth?: number;
}
export interface Mesh {
  positions: Float32Array;
  indices: Uint32Array;
  faces: { first: number; last: number; elements: string[] }[];
}

export interface Geometry {
  features: Feature[];
  bounds?: Point;
}

function numbers(text: string | undefined, separator: RegExp): number[] | undefined {
  if (!text) return;
  const parts = text.split(separator).map(s => s.trim().replace(',', '.'));
  if (parts.some(s => !/^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$/.test(s))) return;
  const values = parts.map(Number);
  return values.every(Number.isFinite) ? values : undefined;
}

function triple(values: number[] | undefined): Point | undefined {
  if (values?.length === 3) return [values[0]!, values[1]!, values[2]!];
}

// Read the same A01 geometry used by already archived runs. Missing fields
// stay missing; the nominal requirements in A02 belong to a separate source.
export function parseGeometry(markdown: string): Geometry {
  const bounds = triple(numbers(/^- Габариты готовой детали по XYZ — (.+?) мм/m.exec(markdown)?.[1], /×/));
  const table = markdown.split('## Элементы детали')[1]?.split(/\n## /)[0] ?? '';
  const features = table.split('\n').flatMap((row) => {
    const columns = row.split(/(?<!\\)\|/).map(value => value.trim().replace(/\\([|_*])/g, '$1'));
    const [, id, kind, , geo, source] = columns;
    if (columns.length !== 7 || !id || !kind || !geo || !source?.startsWith('A01 /')) return [];
    const point = triple(numbers(/Центр XYZ, мм \(([^)]+)\)/.exec(geo)?.[1], /,\s+/));
    const axis = triple(numbers(/Вектор оси \(([^)]+)\)/.exec(geo)?.[1], /,\s+/));
    const size = numbers(/Размеры ([\d.,×\s]+) мм/.exec(geo)?.[1], /×/);
    const diameter = numbers(/Ø\s*([\d.,]+) мм/.exec(geo)?.[1], /\s+/)?.[0];
    const depth = numbers(/Глубина ([\d.,]+) мм/.exec(geo)?.[1], /\s+/)?.[0];
    const faces = Array.from(source.matchAll(/грань\s+#(\d+)/gi), m => Number(m[1]));
    return [{ id, kind, point, axis, faces, size, diameter, depth }];
  });
  return { features, bounds };
}

export async function readGeometry(run: string, summary: string | undefined, signal: AbortSignal): Promise<Geometry> {
  if (!summary) return { features: [] };
  const response = await fetch(artifactUrl(run, summary), { signal });
  return response.ok ? parseGeometry(await response.text()) : { features: [] };
}

export async function readStep(run: string, signal: AbortSignal) {
  const response = await fetch(sourceUrl(run, 'A01'), { signal });
  if (!response.ok) throw new Error('Файл STEP недоступен для этого расчёта.');
  return response.arrayBuffer();
}
