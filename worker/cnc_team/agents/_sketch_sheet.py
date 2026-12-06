"""Векторный лист карты эскизов ЕСТД, ГОСТ 3.1105-2011, формы 7 и 7а."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import hypot
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from reportlab.lib.colors import black, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

if TYPE_CHECKING:
    from ._sketch_geometry import SketchView
    from ._sketch_plan import SketchPlan


Point = tuple[float, float]
Path2D = tuple[Point, ...]
_FONT = "CNC-GOST-Type-A"
# Nominal letter height is the cap height, not the typographic em.
_CAP = 652 / 1024
_LETTER = 3.5 * mm / _CAP
_SMALL = 2.5 * mm / _CAP
_OUTLINE = .5 * mm
_THIN = .2 * mm
_SCALES = (5, 4, 2.5, 2, 1, 1 / 2, 1 / 2.5, 1 / 4, 1 / 5, 1 / 10,
           1 / 15, 1 / 20, 1 / 25, 1 / 40, 1 / 50, 1 / 75, 1 / 100,
           1 / 200, 1 / 400, 1 / 500, 1 / 800, 1 / 1000)


@dataclass(frozen=True)
class Leader:
    anchor: Point
    label: str
    side: Literal["auto", "left", "right"] = "auto"
    requirement_id: str = ""


@dataclass(frozen=True)
class Distance:
    start: Point
    end: Point
    label: str
    axis: Literal["x", "y"]
    side: Literal["min", "max"] = "max"
    requirement_id: str = ""
    outside: float | None = None


@dataclass(frozen=True)
class SheetView:
    title: str
    geometry: SketchView
    annotations: tuple[Leader | Distance, ...] = ()
    cut: tuple[Point, Point] | None = None


@dataclass(frozen=True)
class _Panel:
    x: float
    y: float
    width: float
    height: float

    @property
    def top(self) -> float:
        return self.y + self.height

    @property
    def right(self) -> float:
        return self.x + self.width


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    path = Path(__file__).with_name("fonts") / "GOST-Type-A-Italic.ttf"
    pdfmetrics.registerFont(TTFont(_FONT, str(path)))


def _text(canvas: Canvas, x: float, y: float, value: str, size: float = _SMALL, *,
          max_width: float | None = None) -> None:
    font = _FONT
    if max_width:
        width = pdfmetrics.stringWidth(value, font, size)
        if width > max_width:
            size *= max_width / width
    canvas.setFont(font, size)
    canvas.setFillColor(black)
    canvas.drawString(x, y, value)


def _wrap(value: str, size: float, width: float) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in value.split():
        candidate = f"{line} {word}".strip()
        if line and pdfmetrics.stringWidth(candidate, _FONT, size) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    if line:
        lines.append(line)
    return lines


def _bounds(paths: tuple[Path2D, ...]) -> tuple[float, float, float, float] | None:
    points = [point for path in paths for point in path]
    if not points:
        return None
    x_values, y_values = zip(*points, strict=True)
    return min(x_values), min(y_values), max(x_values), max(y_values)


def _polyline(canvas: Canvas, points: Path2D, *, transform) -> None:
    if len(points) < 2:
        return
    p = canvas.beginPath()
    p.moveTo(*transform(points[0]))
    for point in points[1:]:
        p.lineTo(*transform(point))
    canvas.drawPath(p)


def _hatch(canvas: Canvas, material: tuple[Path2D, ...], panel: _Panel, transform) -> None:
    if not material:
        return
    canvas.saveState()
    clip = canvas.beginPath()
    for points in material:
        if len(points) < 3:
            continue
        clip.moveTo(*transform(points[0]))
        for point in points[1:]:
            clip.lineTo(*transform(point))
        clip.close()
    canvas.clipPath(clip, stroke=0, fill=0, fillMode=0)
    canvas.setStrokeColor(black)
    canvas.setLineWidth(_THIN)
    x = panel.x - panel.height
    while x < panel.right:
        canvas.line(x, panel.y, x + panel.height, panel.top)
        x += 3 * mm * 2 ** .5
    canvas.restoreState()


def _arrow(canvas: Canvas, tip: Point, base: Point) -> None:
    dx, dy = base[0] - tip[0], base[1] - tip[1]
    length = hypot(dx, dy)
    if length < .01:
        return
    ux, uy = dx / length, dy / length
    x, y = tip
    p = canvas.beginPath()
    p.moveTo(x, y)
    p.lineTo(x + 5 * ux - 1.35 * uy, y + 5 * uy + 1.35 * ux)
    p.lineTo(x + 5 * ux + 1.35 * uy, y + 5 * uy - 1.35 * ux)
    p.close()
    canvas.drawPath(p, stroke=0, fill=1)


def _cut(canvas: Canvas, endpoints: tuple[Point, Point], *, from_below: bool) -> None:
    # The section looks towards +Y. On a bottom view +Y points down the sheet.
    direction = -1 if from_below else 1
    for index, (edge, y) in enumerate(endpoints):
        sign = 1 if index else -1
        start, end = edge + sign * 2 * mm, edge + sign * 10 * mm
        canvas.setLineWidth(1 * mm)
        canvas.line(start, y, end, y)
        x = end - sign * 2.5 * mm
        tail = x, y - direction * 7 * mm
        canvas.setLineWidth(_THIN)
        canvas.line(x, y, *tail)
        _arrow(canvas, (x, y), tail)
        _text(canvas, x - 2 * mm, tail[1] - (5 * mm if direction > 0 else -1 * mm), "А", _LETTER)


def _dimension(canvas: Canvas, mark: Distance, panel: _Panel, transform, cut=None) -> None:
    a, b = transform(mark.start), transform(mark.end)
    horizontal = mark.axis == "x"
    i, j = (0, 1) if horizontal else (1, 0)
    if abs(a[i] - b[i]) < 1:
        return
    sign = 1 if mark.side == "max" else -1
    outer = (max(a[j], b[j]) if sign == 1 else min(a[j], b[j])) + 10 * mm * sign
    if mark.outside is not None:
        ref = (0, mark.outside) if horizontal else (mark.outside, 0)
        outer = transform(ref)[j] + (10 if horizontal else 17) * mm * sign
    ends = ((a[0], outer), (b[0], outer)) if horizontal else ((outer, a[1]), (outer, b[1]))
    canvas.saveState()
    canvas.setStrokeColor(black)
    canvas.setFillColor(black)
    canvas.setLineWidth(_THIN)
    for point, end in zip((a, b), ends, strict=True):
        extended = (end[0], end[1] + 3 * sign) if horizontal else (end[0] + 3 * sign, end[1])
        if not horizontal and cut and abs(point[1] - cut[0][1]) < .01:
            # Leave white space on either side of the cutting-plane strokes.
            lo, hi = sorted((point[0], extended[0]))
            for start, stop in ((cut[0][0] - 11.5*mm, cut[0][0] - .5*mm),
                                (cut[1][0] + .5*mm, cut[1][0] + 11.5*mm)):
                if lo < start:
                    canvas.line(lo, point[1], min(hi, start), point[1])
                lo = max(lo, stop)
            if lo < hi:
                canvas.line(lo, point[1], hi, point[1])
        else:
            canvas.line(*point, *extended)
    canvas.line(*ends[0], *ends[1])
    _arrow(canvas, ends[0], ends[1])
    _arrow(canvas, ends[1], ends[0])
    # Draw the label in local coordinates, above a horizontal dimension or
    # counterclockwise along a vertical one, readable from the right edge.
    canvas.translate((ends[0][0] + ends[1][0]) / 2, (ends[0][1] + ends[1][1]) / 2)
    if not horizontal:
        canvas.rotate(90)
    nominal, _, deviation = mark.label.rpartition(" ")
    upper, slash, lower = deviation.partition("/")
    stacked = bool(nominal and slash)
    nominal_width = pdfmetrics.stringWidth(nominal, _FONT, _LETTER)
    width = (nominal_width + 1 + max(pdfmetrics.stringWidth(v, _FONT, _SMALL) for v in (upper, lower))
             if stacked else pdfmetrics.stringWidth(mark.label, _FONT, _LETTER))
    length = abs(a[i] - b[i])
    x = -width / 2 if length >= width + 4 * mm else length / 2 + 3 * mm
    if x > 0:
        canvas.line(length / 2, 0, x + width, 0)
    if stacked:
        _text(canvas, x, 2.6 * mm, nominal, _LETTER)
        if upper != "0":
            _text(canvas, x + nominal_width + 1, 4.4 * mm, upper)
        if lower != "0":
            _text(canvas, x + nominal_width + 1, .8 * mm, lower)
    else:
        _text(canvas, x, 1.2 * mm, mark.label, _LETTER)
    canvas.restoreState()


def _leaders(canvas: Canvas, marks: list[Leader], panel: _Panel, transform) -> None:
    groups: dict[str, list[tuple[Point, str]]] = {"left": [], "right": []}
    midpoint = panel.x + panel.width / 2
    for mark in marks:
        anchor = transform(mark.anchor)
        side = mark.side if mark.side != "auto" else ("left" if anchor[0] < midpoint else "right")
        groups[side].append((anchor, mark.label))

    for side, group in groups.items():
        top = panel.top - 47
        for (ax, ay), label in sorted(group, reverse=True, key=lambda row: row[0][1]):
            width = pdfmetrics.stringWidth(label, _FONT, _SMALL)
            y = min(top, max(panel.y + 33, ay + 20))
            top = y - 19
            x = panel.x + 6 if side == "left" else panel.right - 6 - width
            knee = x + width + 4 if side == "left" else x - 4
            canvas.setStrokeColor(black)
            canvas.setFillColor(black)
            canvas.setLineWidth(_THIN)
            canvas.line(ax, ay, knee, y - 4)
            canvas.line(knee, y - 4, x if side == "left" else x + width, y - 4)
            _arrow(canvas, (ax, ay), (knee, y - 4))
            canvas.setFillColor(white)
            canvas.rect(x - 1.5, y - 1, width + 3, 10, stroke=0, fill=1)
            _text(canvas, x, y, label)


def _measurements(plan: SketchPlan, view: SheetView, *, section: bool) -> tuple[Leader | Distance, ...]:
    if view.annotations:
        return view.annotations
    bounds = _bounds(view.geometry.highlighted)
    if bounds is None:
        return ()
    left, bottom, right, top = bounds
    middle_y = (bottom + top) / 2
    result: list[Leader | Distance] = []
    frame = view.geometry.frame
    silhouette = _view_bounds(view)
    datums = {base.feature_id: base for base in plan.datums}
    for feature in plan.features:
        center = frame.project(feature.center_mm) if feature.center_mm else None
        for item in plan.dimensions:
            req = item.requirement
            if req.feature_id != feature.feature_id:
                continue
            key, label = req.requirement_id, item.value
            if not section and center and len(plan.features) == 1 and item.role in ("x", "y") and len(req.datum_ids) == 1:
                datum = datums.get(req.datum_ids[0])
                axis = 0 if item.role == "x" else 1
                if not datum or not datum.center_mm or not datum.axis or abs(datum.axis[axis]) < .999:
                    continue
                point = frame.project(datum.center_mm)
                if axis == 0:
                    above = center[1] > (silhouette[1] + silhouette[3]) / 2 + .01
                    edge = silhouette[3] if above else silhouette[1]
                    result.append(Distance((point[0], edge), center, label, "x", "max" if above else "min", key, edge))
                else:
                    result.append(Distance((silhouette[2], point[1]), center, label, "y", "max", key, silhouette[2]))
            elif not section and plan.operation.operation_code == "OP40" and item.role == "diameter" and center and feature.diameter_mm:
                side = "left" if center[0] < (left + right) / 2 else "right"
                near = center[0] + feature.diameter_mm / 2 * (-1 if side == "left" else 1), center[1]
                anchor = min((p for path in view.geometry.highlighted for p in path), key=lambda p: hypot(p[0]-near[0], p[1]-near[1]))
                result.append(Leader(anchor, f"{feature.feature_id}  {label}", side, key))
            elif section and plan.operation.operation_code == "OP25" and item.role == "width":
                # A step width is the land between two edges of the cut, not
                # the bounding box of all faces associated with that step.
                candidates = [(a, b) for path in view.geometry.highlighted for a, b in zip(path, path[1:])
                              if abs(a[1] - b[1]) < .02 and abs(abs(a[0]-b[0]) - req.nominal) < .035]
                if len(candidates) == 1:
                    a, b = candidates[0]
                    result.append(Distance(a, b, label, "x", requirement_id=key))
            elif section and item.role == "z" and feature.feature_id == "E01":
                x0, y0, x1, y1 = silhouette
                result.append(Distance((x0, y0), (x0, y1), label, "y", "min", key))
            elif not section and feature.feature_id == "E01" and item.role in ("width", "length"):
                x0, y0, x1, y1 = silhouette
                if item.role == "width":
                    result.append(Distance((x0, y0), (x1, y0), label, "x", "min", key))
                else:
                    result.append(Distance((x1, y0), (x1, y1), label, "y", "max", key, x1))
            elif section and len(plan.features) == 1 and item.role == "diameter" and plan.operation.operation_code != "OP40":
                result.append(Distance((left, top), (right, top), label, "x", requirement_id=key))
            elif section and item.role in {"depth", "z"} and len(plan.features) == 1:
                result.append(Distance((right, bottom), (right, top), label, "y", requirement_id=key))
            elif not section and item.role == "width" and len(plan.features) == 1 and plan.operation.operation_code != "OP25":
                points = [p for path in view.geometry.highlighted for p in path]
                a, b = (max((p for p in points if abs(p[0] - x) < 1e-5), key=lambda p: p[1]) for x in (left, right))
                result.append(Distance(a, b, label, "x", requirement_id=key, outside=top))
            elif not section and item.role == "length" and len(plan.features) == 1:
                points = [p for path in view.geometry.highlighted for p in path]
                a, b = (min((p for p in points if abs(p[1] - y) < 1e-5), key=lambda p: p[0]) for y in (bottom, top))
                result.append(Distance(a, b, label, "y", "min", key))
    if not section and len(plan.features) == 1 and plan.features[0].diameter_mm and not any(isinstance(v, Leader) for v in result):
        anchor = min((p for path in view.geometry.highlighted for p in path), key=lambda p: hypot(p[0]-right, p[1]-middle_y))
        result.append(Leader(anchor, plan.features[0].feature_id))
    requirements = {d.requirement.requirement_id: d.requirement for d in plan.dimensions}
    verified = []
    for mark in result:
        if isinstance(mark, Distance):
            req = requirements[mark.requirement_id]
            axis = 0 if mark.axis == "x" else 1
            measured = abs(mark.end[axis] - mark.start[axis])
            low = req.lower if req.lower is not None else req.nominal
            high = req.upper if req.upper is not None else req.nominal
            if not (low - .035 <= measured <= high + .035):
                continue  # Retain the sourced requirement in notes without a false dimension line.
        verified.append(mark)
    return tuple(verified)


def _view_bounds(view: SheetView) -> tuple[float, float, float, float]:
    bounds = _bounds(view.geometry.paths + view.geometry.material)
    if bounds is None:
        raise ValueError(f"Для вида «{view.title}» нет линий модели STEP.")
    return bounds


def _shared_scale(panels: tuple[_Panel, ...], views: tuple[SheetView, ...]) -> tuple[float, str]:
    fits = []
    for panel, view in zip(panels, views, strict=True):
        x1, y1, x2, y2 = _view_bounds(view)
        fits.append(min((panel.width - 24 * mm) / max(x2 - x1, .01),
                        (panel.height - 31 * mm) / max(y2 - y1, .01)) / mm)
    fit = min(fits)
    scale = next((ratio for ratio in _SCALES if ratio <= fit), None)
    if scale is None:
        raise ValueError("Размер детали превышает область формы 7 при допустимых масштабах.")
    label = f"{scale:g}:1" if scale >= 1 else f"1:{1 / scale:g}"
    return scale * mm, label.replace(".", ",")


def _datum_marks(canvas: Canvas, view: SheetView, plan: SketchPlan, transform) -> None:
    """Identify a referenced datum only where its measured plane projects to an edge."""
    frame = view.geometry.frame
    for base in plan.datums:
        if not base.axis or not base.center_mm:
            continue
        normal = tuple(sum(a*b for a, b in zip(base.axis, unit)) for unit in (frame.u, frame.v))
        axis = 0 if abs(normal[0]) > .999 else 1 if abs(normal[1]) > .999 else None
        if axis is None:
            continue
        coord = frame.project(base.center_mm)[axis]
        edges = [(a, b) for path in view.geometry.paths for a, b in zip(path, path[1:])
                 if max(abs(a[axis] - coord), abs(b[axis] - coord)) < .02]
        if not edges:
            continue
        a, b = max(edges, key=lambda pair: abs(pair[0][1-axis] - pair[1][1-axis]))
        if abs(b[1-axis] - a[1-axis]) < 4:
            continue
        # Keep the datum away from the cut arrows on vertical contours.
        factor = .72
        if axis == 0 and view.cut:
            cut_y = view.cut[0][1]
            factor = max((.22, .78), key=lambda t: abs(a[1] + t*(b[1]-a[1]) - cut_y))
        x, y = transform((a[0] + factor*(b[0]-a[0]), a[1] + factor*(b[1]-a[1])))
        dx, dy = normal
        path = canvas.beginPath()
        path.moveTo(x + 1.6*mm*dy, y - 1.6*mm*dx)
        path.lineTo(x - 1.6*mm*dy, y + 1.6*mm*dx)
        path.lineTo(x + 2.7*mm*dx, y + 2.7*mm*dy)
        path.close()
        canvas.setFillColor(black)
        canvas.drawPath(path, fill=1, stroke=0)
        label = plan.datum_labels.get(base.feature_id, base.feature_id)
        width = max(6*mm, pdfmetrics.stringWidth(label, _FONT, _SMALL) + 2*mm)
        half = width/2 if axis == 0 else 2.5*mm
        cx, cy = x + (3.7*mm + half)*dx, y + (3.7*mm + half)*dy
        canvas.setLineWidth(_THIN)
        canvas.line(x + 2.7*mm*dx, y + 2.7*mm*dy, x + 3.7*mm*dx, y + 3.7*mm*dy)
        canvas.rect(cx-width/2, cy-2.5*mm, width, 5*mm)
        label_width = pdfmetrics.stringWidth(label, _FONT, _SMALL)
        _text(canvas, cx - label_width/2, cy - 1.25*mm, label)


def _draw_view(canvas: Canvas, panel: _Panel, view: SheetView, plan: SketchPlan,
               scale: float, *, section: bool) -> set[str]:
    geometry = view.geometry
    low_x, low_y, high_x, high_y = _view_bounds(view)
    width, height = high_x - low_x, high_y - low_y
    sx = panel.x + (panel.width - width * scale) / 2
    sy = panel.y + (panel.height - height * scale) / 2 - 4.5 * mm

    def transform(point: Point) -> Point:
        return sx + (point[0] - low_x) * scale, sy + (point[1] - low_y) * scale

    heading = pdfmetrics.stringWidth(view.title, _FONT, _LETTER)
    _text(canvas, panel.x + (panel.width - heading) / 2, panel.top - 12, view.title, _LETTER)
    _hatch(canvas, geometry.material, panel, transform)
    # Centre lines remain thin and extend beyond the circle in both directions.
    canvas.saveState()
    canvas.setLineWidth(_THIN)
    canvas.setDash([6 * mm, mm, .5 * mm, mm])
    if not section:
        centers = []
        for path in geometry.paths:
            if len(path) < 12 or hypot(path[0][0] - path[-1][0], path[0][1] - path[-1][1]) > .02:
                continue
            x0, y0, x1, y1 = _bounds((path,))
            cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2
            if r and all(abs(hypot(x-cx, y-cy) - r) < .05 for x, y in path):
                centers.append((cx, cy, r))
        if len(plan.features) == 1:
            feature = plan.features[0]
            if feature.center_mm and not feature.diameter_mm and feature.dimensions_mm:
                cx, cy = geometry.frame.project(feature.center_mm)
                centers.append((cx, cy, 2.5))
        for cx, cy, radius in centers:
            x, y = transform((cx, cy))
            extent = radius * scale + 2 * mm
            canvas.line(x - extent, y, x + extent, y)
            canvas.line(x, y - extent, x, y + extent)
    else:
        for feature in plan.features:
            if feature.diameter_mm and feature.center_mm and abs(feature.center_mm[1] - geometry.frame.origin[1]) < .02:
                x, _ = transform(geometry.frame.project(feature.center_mm))
                canvas.line(x, sy - 3 * mm, x, sy + height * scale + 3 * mm)
    canvas.restoreState()
    canvas.setStrokeColor(black)
    canvas.setLineWidth(_OUTLINE)
    canvas.setLineJoin(1)
    for path in geometry.paths:
        _polyline(canvas, path, transform=transform)
    canvas.setLineWidth(2 * _OUTLINE)
    for path in geometry.highlighted:
        _polyline(canvas, path, transform=transform)
    if not section:
        _datum_marks(canvas, view, plan, transform)
    cut = (transform(view.cut[0]), transform(view.cut[1])) if view.cut else None
    if cut:
        _cut(canvas, cut, from_below=view.title == "Вид снизу")
    marks = _measurements(plan, view, section=section)
    for mark in marks:
        if isinstance(mark, Distance):
            _dimension(canvas, mark, panel, transform, cut)
    _leaders(canvas, [mark for mark in marks if isinstance(mark, Leader)], panel, transform)


    drawn = {mark.requirement_id for mark in marks if mark.requirement_id}
    if section and len(plan.features) == 1 and geometry.highlighted:
        rough = next((d for d in plan.dimensions if d.role == "roughness" and d.requirement.upper is not None
                      and d.requirement.lower is None and d.requirement.unit in {"um", "µm", "μm", "мкм"}), None)
        surface = plan.surface_locations.get(rough.requirement.requirement_id, "") if rough else ""
        is_bore = bool(plan.features[0].diameter_mm)
        if rough and ((is_bore and surface == "цилиндрическая поверхность") or
                      (not is_bore and surface == "дно кармана")):
            # Anchor on a real cut edge, at the bottom of the pocket or the bore wall.
            lines = [(a, b) for path in geometry.highlighted for a, b in zip(path, path[1:])
                     if (abs(a[0] - b[0]) < .02 if is_bore else abs(a[1] - b[1]) < .02)]
            if lines:
                a, b = max(lines, key=lambda ab: (ab[0][0] if is_bore else -ab[0][1], hypot(ab[0][0]-ab[1][0], ab[0][1]-ab[1][1])))
                x, y = transform(((a[0] + b[0])/2, (a[1] + b[1])/2))
                # Approach a pocket floor from its open side. On a bore, route
                # the leader through the opening, clear of the diameter above.
                shelf_y = sy - 9 * mm if is_bore else sy + height * scale + 8 * mm
                shelf_x = max(panel.x + 2 * mm, min(x - (2 if is_bore else 12) * mm, panel.right - 34 * mm))
                knee = (shelf_x, shelf_y)
                canvas.setLineWidth(_THIN)
                canvas.line(x, y, *knee)
                _arrow(canvas, (x, y), knee)
                kx, ky = knee
                canvas.line(kx, ky, kx + 10 * mm, ky)
                vx = kx + 6 * mm
                canvas.line(vx - 1.5 * mm, ky + 2.6 * mm, vx, ky)
                canvas.line(vx, ky, vx + 4 * mm, ky + 6.9 * mm)
                canvas.line(vx - 1.5 * mm, ky + 2.6 * mm, vx + 1.5 * mm, ky + 2.6 * mm)
                canvas.line(vx + 4 * mm, ky + 6.9 * mm, vx + 24 * mm, ky + 6.9 * mm)
                value = f"{rough.requirement.upper:g}".replace(".", ",")
                _text(canvas, vx + 5 * mm, ky + 3 * mm, f"Ra {value}")
                drawn.add(rough.requirement.requirement_id)
    return drawn


def _form(canvas: Canvas, plan: SketchPlan, part_name: str, filename: str,
          page: int, total: int) -> None:
    """Б1ф3, Б2ф1, Б5ф1, Б6ф1. Размеры блоков по приложению В ГОСТ 3.1103."""
    left, right, top = 5.5, 291.5, 190

    def line(x1, y1, x2, y2):
        canvas.line(x1 * mm, y1 * mm, x2 * mm, y2 * mm)

    def cell(x, y, w, h, value="", padding=1.3):
        canvas.rect(x * mm, y * mm, w * mm, h * mm)
        if value:
            _text(canvas, (x + padding) * mm, (y + (h - 2.5) / 2) * mm,
                  str(value), max_width=(w - 2 * padding) * mm)

    def grid(x, y, widths, rows):
        for w in widths:
            cell(x, y, w, rows * 4.25)
            x += w
        for i in range(1, rows):
            line(x - sum(widths), y + i * 4.25, x, y + i * 4.25)

    canvas.setLineWidth(_OUTLINE)
    canvas.rect(left * mm, 5 * mm, (right - left) * mm, (top - 5) * mm)
    canvas.setLineWidth(_THIN)
    # Б4 and Б3 in the horizontal binding margin. The signature cells stay
    # empty until the document is signed; the run timestamp is not a signature.
    for index in range(3):
        widths = (18.2, 57.2) if index == 1 else (18.2, 20.8, 20.8, 15.6)
        grid(left, top + index * 4.25, widths, 1)
    for i, label in enumerate(("Подл.", "Взам.", "Дубл.")):
        _text(canvas, (left + 1.3) * mm, (top + .85 + 4.25 * i) * mm, label)
    widths = (10.4, 10.4, 23.4, 20.8, 15.6)
    grid(right - 2 * sum(widths), top, widths, 2)
    grid(right - sum(widths), top, widths, 4)
    _text(canvas, 89 * mm, 198 * mm, "ГОСТ 3.1105-2011")
    _text(canvas, 89 * mm, 193 * mm, "Форма 7" if page == 1 else "Форма 7а")

    y = top - 8.5
    if page == 1:
        cell(left, y, 208, 8.5)
        line(left + 148.2, top, left + 148.2, top - 4.25)
        cell(left + 208, y, 46.8, 8.5)
        cell(right - 31.2, y, 15.6, 8.5, str(total))
        cell(right - 15.6, y, 15.6, 8.5, str(page))
        grid(left, y - 21.25, (23.4, 36.4, 20.8, 15.6), 5)
        _text(canvas, (left + 1.3) * mm, (y - 3.4) * mm, "Разраб.")
        _text(canvas, (left + 1.3) * mm, (y - 20.4) * mm, "Н. контр.")
        x = left + 96.2
        for width, value in ((41.6, ""), (59.8, plan.part_id), (41.6, ""), (46.8, "")):
            cell(x, y - 12.75, width, 12.75, value)
            x += width
        base_y = y - 21.25
        x = left + 96.2
        cell(x, base_y, 145.6, 8.5)
        line(x + 13, y - 12.75, x + 13, y - 17)
        _text(canvas, (x + 14.3) * mm, (base_y + 3) * mm, part_name, max_width=130 * mm)
        x += 145.6
        cell(x, base_y, 44.2, 8.5)
        for offset in (10.4, 20.8, 31.2):
            line(x + offset, y - 12.75, x + offset, y - 17)
        _text(canvas, (x + 21.8) * mm, (base_y + 3) * mm, plan.operation.workstation_id, max_width=9 * mm)
        _text(canvas, (x + 32.5) * mm, (base_y + 3) * mm, plan.operation.number, max_width=10.4 * mm)
    else:
        cell(left, y, 223.6, 8.5)
        line(left + 163.8, top, left + 163.8, top - 4.25)
        cell(right - 62.4, y, 46.8, 8.5)
        cell(right - 15.6, y, 15.6, 8.5, str(page))
        x = right - 119.6
        for width, value in ((59.8, plan.part_id), (46.8, ""), (13, plan.operation.number)):
            cell(x, y - 12.75, width, 12.75, value)
            x += width
    x = left
    for width, value in ((23.4, "КЭ"), (196.2, "Карта эскизов"), (50.8, filename),
                         (15.6, plan.revision if _fits_revision(plan.revision) else "См. ТТ")):
        cell(x, 5, width, 8.5, value, padding=1 if width == 15.6 else 1.3)
        x += width


def _fits_revision(revision: str) -> bool:
    return pdfmetrics.stringWidth(revision, _FONT, _SMALL) <= (15.6 - 2) * mm


def _technical_notes(plan: SketchPlan, operation_card: str, drawn: set[str]) -> list[str]:
    fixtures = ", ".join(dict.fromkeys(t.fixture_id for t in plan.transitions if t.fixture_id))
    setup = plan.operation.setup.rstrip(".") + "."
    items = [f"{setup} Приспособление {fixtures}." if fixtures else setup]
    for dimension in plan.dimensions:
        req = dimension.requirement
        if req.requirement_id in drawn:
            continue
        bases = ", ".join(plan.datum_labels.get(base, base) for base in req.datum_ids)
        reference = f" от базы {bases}" if len(req.datum_ids) == 1 else f" от баз {bases}" if bases else ""
        value = dimension.value.replace("/", "; ") if dimension.role != "other" else dimension.value
        if dimension.role == "radius" and plan.operation.operation_code == "OP30":
            items.append(f"Радиусы скруглений кармана {req.feature_id} {value}.")
        elif dimension.role == "roughness" and plan.surface_locations.get(req.requirement_id):
            items.append(f"{req.feature_id}, {plan.surface_locations[req.requirement_id]}. {dimension.label} {value}.")
        else:
            items.append(f"{req.feature_id}. {dimension.label}{reference} {value}.")
    if not _fits_revision(plan.revision):
        items.append(f"Версия документа — {plan.revision}.")
    items.append(f"Переходы {', '.join(t.transition_code for t in plan.transitions)}. ОК {plan.operation.number} ({operation_card}).")
    return [f"{i}. {note}" for i, note in enumerate(items, 1)]


def write_sheet(path: Path, *, plan: SketchPlan, views: tuple[SheetView, ...],
                part_name: str, operation_card: str) -> None:
    if not 1 <= len(views) <= 2:
        raise ValueError("Для карты эскизов нужен вид или вид с сечением.")
    _register_fonts()
    canvas = Canvas(str(path), pagesize=landscape(A4), pageCompression=1, invariant=1)
    canvas.setSubject("Проект операционного эскиза для нормоконтроля")
    canvas.setTitle(f"Карта эскизов • {plan.part_id} • операция {plan.operation.number}")
    width = 280 / len(views)
    panels = tuple(_Panel((8.5 + i * width) * mm, 43 * mm, width * mm, 106 * mm)
                   for i in range(len(views)))
    scale, scale_label = _shared_scale(panels, views)
    drawn = set()
    for index, (panel, view) in enumerate(zip(panels, views, strict=True)):
        drawn.update(_draw_view(canvas, panel, view, plan, scale, section=bool(index)))
    notes = _technical_notes(plan, operation_card, drawn)
    lines = [line for note in notes for line in _wrap(note, _SMALL, 271 * mm)]
    pages = [lines[:6]]
    pages.extend(lines[i:i + 25] for i in range(6, len(lines), 25))
    for i, page in enumerate(pages, 1):
        _form(canvas, plan, part_name, path.name, i, len(pages))
        if i == 1:
            _text(canvas, 11 * mm, 153 * mm, f"Операция {plan.operation.number}. {plan.operation_name}",
                  _LETTER, max_width=227 * mm)
            _text(canvas, 257 * mm, 153 * mm, f"М {scale_label}", _LETTER)
        y = 18 + 5 * (len(page) - 1) if i == 1 else 155
        for text in page:
            _text(canvas, 11 * mm, y * mm, text)
            y -= 5
        canvas.showPage()
    canvas.save()
