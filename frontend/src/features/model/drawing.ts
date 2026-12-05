import { drawAnnotation, type Annotation } from './annotations';
import type { Mesh, Point } from './data';

export interface Camera {
  yaw: number;
  pitch: number;
  zoom: number;
}
export const home: Camera = { yaw: -1.03, pitch: 0.64, zoom: 1 };
interface Triangle {
  vertices: Point;
  edges: boolean[];
  tone: number;
  elements: string[];
}

function subtract(a: Point, b: Point): Point {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}

export function prepareModel(meshes: Mesh[]) {
  const points: Point[] = [];
  const triangles: Triangle[] = [];
  const linkedElements = new Set<string>();
  const low: Point = [Infinity, Infinity, Infinity],
    high: Point = [-Infinity, -Infinity, -Infinity];
  for (const mesh of meshes) {
    const offset = points.length;
    for (let i = 0; i < mesh.positions.length; i += 3) {
      const p: Point = [mesh.positions[i]!, mesh.positions[i + 1]!, mesh.positions[i + 2]!];
      points.push(p);
      for (const k of [0, 1, 2] as const) {
        low[k] = Math.min(low[k], p[k]);
        high[k] = Math.max(high[k], p[k]);
      }
    }
    const faces = mesh.faces.length
      ? mesh.faces
      : [{ first: 0, last: mesh.indices.length / 3 - 1, elements: [] }];
    const edgeKey = (a: number, b: number) => Math.min(a, b) + '/' + Math.max(a, b);
    for (const face of faces) {
      face.elements.forEach((id) => linkedElements.add(id));
      const counts = new Map<string, number>();
      for (let i = face.first; i <= face.last; i++) {
        for (let k = 0; k < 3; k++) {
          const key = edgeKey(mesh.indices[i * 3 + k]!, mesh.indices[i * 3 + ((k + 1) % 3)]!);
          counts.set(key, (counts.get(key) ?? 0) + 1);
        }
      }
      for (let i = face.first; i <= face.last; i++) {
        const vertices: Point = [
          mesh.indices[3 * i]! + offset,
          mesh.indices[3 * i + 1]! + offset,
          mesh.indices[3 * i + 2]! + offset,
        ];
        const a = points[vertices[0]]!,
          b = points[vertices[1]]!,
          c = points[vertices[2]]!;
        const u = subtract(b, a),
          v = subtract(c, a);
        const nx = u[1] * v[2] - u[2] * v[1],
          ny = u[2] * v[0] - u[0] * v[2],
          nz = u[0] * v[1] - u[1] * v[0];
        const tone = (0.15 * nx - 0.36 * ny + 0.9 * nz) / (Math.hypot(nx, ny, nz) || 1);
        const edges = vertices.map(
          (a, k) => counts.get(edgeKey(a - offset, vertices[(k + 1) % 3]! - offset)) === 1,
        );
        triangles.push({ vertices, edges, tone, elements: face.elements });
      }
    }
  }
  if (!triangles.length) throw new Error('В модели нет отображаемых граней.');
  const center: Point = [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2];
  const span = subtract(high, low);
  return { points, triangles, low, high, center, span, linkedElements };
}
export type Drawing = ReturnType<typeof prepareModel>;

// Orthographic depth testing also works on workstations with WebGL disabled.
function fillFace(image: ImageData, depth: Float32Array, a: Point, b: Point, c: Point, rgb: Point) {
  const width = image.width;
  const xmin = Math.max(0, Math.floor(Math.min(a[0], b[0], c[0])));
  const xmax = Math.min(width - 1, Math.ceil(Math.max(a[0], b[0], c[0])));
  const ymin = Math.max(0, Math.floor(Math.min(a[1], b[1], c[1])));
  const ymax = Math.min(image.height - 1, Math.ceil(Math.max(a[1], b[1], c[1])));
  const bx = b[0] - a[0],
    by = b[1] - a[1],
    cx = c[0] - a[0],
    cy = c[1] - a[1];
  const area = bx * cy - by * cx;
  if (Math.abs(area) < 1e-7) return;
  const du = cy / area,
    dv = -by / area;
  for (let y = ymin; y <= ymax; y++) {
    const py = y + 0.5 - a[1],
      px = xmin + 0.5 - a[0];
    let u = (px * cy - py * cx) / area,
      v = (bx * py - by * px) / area;
    for (let x = xmin; x <= xmax; x++, u += du, v += dv) {
      if (u < -1e-7 || v < -1e-7 || u + v > 1.0000001) continue;
      const z = a[2] + u * (b[2] - a[2]) + v * (c[2] - a[2]);
      const index = y * width + x;
      if (z < depth[index]!) continue;
      depth[index] = z;
      image.data[index * 4] = rgb[0];
      image.data[index * 4 + 1] = rgb[1];
      image.data[index * 4 + 2] = rgb[2];
      image.data[index * 4 + 3] = 255;
    }
  }
}

function drawEdge(
  ctx: CanvasRenderingContext2D,
  depth: Float32Array,
  a: Point,
  b: Point,
  tolerance: number,
) {
  const { width, height } = ctx.canvas;
  const dx = b[0] - a[0],
    dy = b[1] - a[1];
  const steps = Math.max(1, Math.ceil(Math.hypot(dx, dy)));
  let penDown = false;
  for (let i = 0; i <= steps; i++) {
    const t = i / steps,
      x = a[0] + t * dx,
      y = a[1] + t * dy;
    if (x < 0 || x >= width || y < 0 || y >= height) {
      penDown = false;
      continue;
    }
    const visible =
      a[2] + t * (b[2] - a[2]) + tolerance >= depth[Math.floor(y) * width + Math.floor(x)]!;
    if (visible && penDown) ctx.lineTo(x, y);
    else if (visible) ctx.moveTo(x, y);
    penDown = visible;
  }
}

export function draw(
  canvas: HTMLCanvasElement,
  model: Drawing,
  camera: Camera,
  selected: string[],
  annotation?: Annotation,
) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const w = canvas.clientWidth,
    h = canvas.clientHeight,
    dpr = Math.min(devicePixelRatio || 1, 2);
  if (!w || !h) return;
  if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const cx = Math.cos(camera.yaw),
    sx = Math.sin(camera.yaw),
    cz = Math.cos(camera.pitch),
    sz = Math.sin(camera.pitch);
  const scale =
    (Math.min(w * 0.86, h * 1.07) / Math.max(Math.hypot(...model.span), 1e-6)) * camera.zoom;
  const project = (p: Point): Point => {
    const x = p[0] - model.center[0],
      y = p[1] - model.center[1],
      z = p[2] - model.center[2];
    const side = cx * x + sx * y;
    return [
      (w / 2 + (-sx * x + cx * y) * scale) * dpr,
      (h / 2 + (sz * side - cz * z) * scale) * dpr,
      cz * side + sz * z,
    ];
  };
  const pos = model.points.map(project);
  const image = ctx.createImageData(canvas.width, canvas.height);
  const depth = new Float32Array(image.width * image.height).fill(-Infinity);
  const highlighted = new Set(selected);
  const edges: { a: Point; b: Point; active: boolean }[] = [];
  for (const triangle of model.triangles) {
    const [ai, bi, ci] = triangle.vertices;
    const a = pos[ai]!,
      b = pos[bi]!,
      c = pos[ci]!;
    const active = triangle.elements.some((id) => highlighted.has(id));
    const shade = Math.round(50 + 35 * triangle.tone);
    const rgb: Point = active
      ? [shade + 123, shade + 19, Math.max(15, shade - 19)]
      : [shade, shade + 13, shade + 18];
    fillFace(image, depth, a, b, c, rgb);
    if (triangle.edges[0]) edges.push({ a, b, active });
    if (triangle.edges[1]) edges.push({ a: b, b: c, active });
    if (triangle.edges[2]) edges.push({ a: c, b: a, active });
  }
  ctx.putImageData(image, 0, 0);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'round';
  for (const active of [false, true]) {
    ctx.strokeStyle = active ? '#ffbf87' : '#b6c6c6';
    ctx.lineWidth = (active ? 1.45 : 1.0) * dpr;
    ctx.beginPath();
    for (const edge of edges) {
      if (edge.active === active) drawEdge(ctx, depth, edge.a, edge.b, 1.3 / (scale * dpr));
    }
    ctx.stroke();
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  if (annotation) {
    const cssProject = (point: Point): Point => {
      const [x, y, z] = project(point);
      return [x / dpr, y / dpr, z];
    };
    const occluded = ([x, y, z]: Point) => {
      const px = Math.floor(x * dpr), py = Math.floor(y * dpr);
      return px >= 0 && px < image.width && py >= 0 && py < image.height
        && z + 1.5 / scale < depth[py * image.width + px]!;
    };
    drawAnnotation(ctx, annotation, cssProject, model.low, model.high, [cz * cx, cz * sx, sz], w, h, occluded);
  }
}
