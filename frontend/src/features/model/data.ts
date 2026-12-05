import { artifactUrl, sourceUrl } from '../../api/client';

export type Point = [number, number, number];
export interface Feature {
  id: string;
  faces: number[];
  point?: Point;
}
export interface Mesh {
  positions: Float32Array;
  indices: Uint32Array;
  faces: { first: number; last: number; elements: string[] }[];
}

// Older deployments already publish the agent's input summary. Only its feature
// table contains model-space coordinates and bounded STEP face references.
export async function readFeatures(
  run: string,
  summary: string | undefined,
  signal: AbortSignal,
): Promise<Feature[]> {
  if (!summary) return [];
  const response = await fetch(artifactUrl(run, summary), { signal });
  if (!response.ok) return [];
  const table = (await response.text()).split('## Элементы детали')[1]?.split(/\n## /)[0] ?? '';
  return table.split('\n').flatMap((row) => {
    const columns = row.split('|').map((v) => v.trim());
    const [, id, , , geometry, source] = columns;
    if (columns.length !== 7 || !id || !geometry || !source?.includes('A01')) return [];
    const coords = /Центр XYZ, мм \(([^)]+)\)/
      .exec(geometry)?.[1]
      ?.split(/,\s+/)
      .map((n) => Number(n.replace(',', '.')));
    const point =
      coords?.length === 3 && coords.every(Number.isFinite) ? (coords as Point) : undefined;
    const faces = Array.from(source.matchAll(/грань\s+#(\d+)/gi), (m) => Number(m[1]));
    return [{ id, point, faces }];
  });
}

export async function readStep(run: string, signal: AbortSignal) {
  const response = await fetch(sourceUrl(run, 'A01'), { signal });
  if (!response.ok) throw new Error('Файл STEP недоступен для этого расчёта.');
  return response.arrayBuffer();
}
