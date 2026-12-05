import type { Feature, Point } from './data';

export type Axis = 0 | 1 | 2;
export const axes = ['X', 'Y', 'Z'] as const;
export type Annotation =
  | { kind: 'extent'; axis: Axis; label: string }
  | { kind: 'feature'; feature: Feature; label: string };

type Project = (point: Point) => Point;
type Context = CanvasRenderingContext2D;

export function dimension(value: number) {
  return value.toLocaleString('ru-RU', { useGrouping: false, maximumFractionDigits: 6 });
}

export function featureSize(feature: Feature) {
  if (feature.diameter !== undefined) return 'Ø' + dimension(feature.diameter) + ' мм';
  if (feature.size?.length) return feature.size.map(dimension).join(' × ') + ' мм';
  return '';
}

function line(ctx: Context, ax: number, ay: number, bx: number, by: number) {
  ctx.beginPath();
  ctx.moveTo(ax, ay);
  ctx.lineTo(bx, by);
  ctx.stroke();
}

function arrow(ctx: Context, x: number, y: number, dx: number, dy: number) {
  ctx.beginPath();
  ctx.moveTo(x, y);
  ctx.lineTo(x + 6 * dx - 2 * dy, y + 6 * dy + 2 * dx);
  ctx.lineTo(x + 6 * dx + 2 * dy, y + 6 * dy - 2 * dx);
  ctx.closePath();
  ctx.fill();
}

function label(ctx: Context, text: string, x: number, y: number, w: number, h: number) {
  const width = Math.min(ctx.measureText(text).width + 14, w - 8);
  const left = Math.max(4, Math.min(w - width - 4, x - width / 2));
  const top = Math.max(4, Math.min(h - 26, y - 11));
  ctx.fillStyle = '#182327';
  ctx.fillRect(left, top, width, 22);
  ctx.strokeRect(left, top, width, 22);
  ctx.fillStyle = ctx.strokeStyle;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, left + width / 2, top + 11, width - 8);
}

// The selected dimension follows the outer projected edge parallel to its model axis.
function extent(ctx: Context, project: Project, low: Point, high: Point, axis: Axis, text: string, w: number, h: number) {
  const other = ([0, 1, 2] as const).filter(i => i !== axis);
  const start = project(low);
  const end: Point = [...low];
  end[axis] = high[axis];
  const tip = project(end);
  const dx = tip[0] - start[0], dy = tip[1] - start[1];
  const length = Math.hypot(dx, dy);
  if (length < 10) return;
  const ux = dx / length, uy = dy / length;
  let nx = -uy, ny = ux;
  if ((Math.abs(ny) > 0.35 ? ny : nx) < 0) { nx = -nx; ny = -ny; }
  let base = start;
  for (const first of [low, high]) {
    for (const second of [low, high]) {
      const corner: Point = [...low];
      corner[other[0]!] = first[other[0]!];
      corner[other[1]!] = second[other[1]!];
      const p = project(corner);
      if (nx * p[0] + ny * p[1] > nx * base[0] + ny * base[1]) base = p;
    }
  }
  const x = base[0] + 14 * nx, y = base[1] + 14 * ny;
  for (const f of [0, 1]) {
    const ex = base[0] + f * dx, ey = base[1] + f * dy;
    line(ctx, ex + 3 * nx, ey + 3 * ny, ex + 18 * nx, ey + 18 * ny);
  }
  line(ctx, x, y, x + dx, y + dy);
  arrow(ctx, x, y, ux, uy);
  arrow(ctx, x + dx, y + dy, -ux, -uy);
  const clearance = 4 + Math.abs(nx) * (ctx.measureText(text).width + 14) / 2 + Math.abs(ny) * 11;
  label(ctx, text, x + dx / 2 + nx * clearance, y + dy / 2 + ny * clearance, w, h);
}

export function drawAnnotation(ctx: Context, annotation: Annotation, project: Project, low: Point, high: Point,
  view: Point, w: number, h: number, occluded: (p: Point) => boolean) {
  ctx.save();
  ctx.font = '600 12px system-ui';
  ctx.strokeStyle = annotation.kind === 'extent' ? '#b8ded6' : '#ffcb99';
  ctx.fillStyle = ctx.strokeStyle;
  ctx.lineWidth = 1.2;
  if (annotation.kind === 'extent') {
    extent(ctx, project, low, high, annotation.axis, annotation.label, w, h);
  } else if (annotation.feature.point) {
    const { point, axis, diameter } = annotation.feature;
    let anchor = project(point);
    if (axis && diameter && diameter > 0) {
      // A diameter perpendicular to the sightline projects at true relative scale.
      let cross: Point = [axis[1] * view[2] - axis[2] * view[1], axis[2] * view[0] - axis[0] * view[2], axis[0] * view[1] - axis[1] * view[0]];
      if (Math.hypot(...cross) < 0.00001) {
        cross = Math.abs(axis[0]) < 0.8 ? [0, axis[2], -axis[1]] : [-axis[2], 0, axis[0]];
      }
      const length = Math.hypot(...cross);
      if (length > 0) {
        const rim = (sign: number) => project(point.map((x, i) => x + sign * diameter * cross[i]! / (2 * length)) as Point);
        const a = rim(-1), b = rim(1);
        anchor = a[0] < b[0] ? b : a;
        ctx.setLineDash(occluded(anchor) ? [3, 3] : []);
        line(ctx, a[0], a[1], b[0], b[1]);
      }
    }
    const [x, y] = anchor;
    if (x >= 0 && x <= w && y >= 0 && y <= h) {
      const width = Math.min(ctx.measureText(annotation.label).width + 14, w - 8);
      const lx = x > w / 2 ? w - width / 2 - 9 : width / 2 + 9;
      const ly = y < h / 3 ? h - 18 : 18;
      ctx.setLineDash(occluded(anchor) ? [3, 3] : []);
      line(ctx, x, y, lx, ly);
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.arc(x, y, 2.8, 0, 2 * Math.PI);
      ctx.fill();
      label(ctx, annotation.label, lx, ly, w, h);
    }
  }
  ctx.restore();
}
