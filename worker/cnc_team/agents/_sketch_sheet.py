"""Векторный лист карты эскизов по учебной форме A07_01."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from math import hypot
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from reportlab.lib.colors import HexColor, black, white
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

if TYPE_CHECKING:
    from ._sketch_geometry import SketchView
    from ._sketch_plan import SketchPlan


Point = tuple[float, float]
Path2D = tuple[Point, ...]
_REGULAR = "CNC-Sketch-Regular"
_BOLD = "CNC-Sketch-Bold"
_SCALES = ((5, "5:1"), (2, "2:1"), (1, "1:1"), (.5, "1:2"),
           (.2, "1:5"), (.1, "1:10"), (.05, "1:20"))


@dataclass(frozen=True)
class SheetForm:
    title: str
    field_title: str
    page_size: tuple[float, float]
    left: float
    right: float
    top: float
    bottom: float
    footer: float
    field_width: float
    field_min_height: float
    heading_size: float
    normal_size: float
    field_fill: str | None


def read_sheet_form(template: bytes) -> SheetForm:
    """Берёт формат листа, поле и оформление заголовка из выданного A07_01."""
    doc = Document(BytesIO(template))
    headings = [p for p in doc.paragraphs if p.text.strip() == "Карта эскизов КЭ"]
    message = "В A07_01 отсутствует учебная форма «Карта эскизов КЭ»."
    if len(headings) != 1:
        raise ValueError(message)
    heading = headings[0]
    metadata = heading._p.getnext()
    grid = metadata.getnext() if metadata is not None and metadata.tag == qn("w:p") else None
    if grid is None or grid.tag != qn("w:tbl"):
        raise ValueError(message)
    table = Table(grid, doc._body)
    if len(table.columns) != 1 or len(table.rows) != 2 or table.rows[1].height is None:
        raise ValueError(message)
    cell = table.cell(0, 0)
    shading = cell._tc.xpath("./w:tcPr/w:shd")
    fill = shading[0].get(qn("w:fill")) if shading else None
    page = doc.sections[-1]
    return SheetForm(heading.text, cell.text, (page.page_width.pt, page.page_height.pt),
                     page.left_margin.pt, page.right_margin.pt, page.top_margin.pt, page.bottom_margin.pt,
                     page.footer_distance.pt,
                     table.columns[0].width.pt, table.rows[1].height.pt,
                     heading.style.font.size.pt, doc.styles["Normal"].font.size.pt,
                     fill if fill and fill.lower() != "auto" else None)


@dataclass(frozen=True)
class Leader:
    anchor: Point
    label: str
    side: Literal["auto", "left", "right"] = "auto"


@dataclass(frozen=True)
class Distance:
    start: Point
    end: Point
    label: str
    axis: Literal["x", "y"]
    side: Literal["min", "max"] = "max"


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
    candidates = (
        (Path("C:/Windows/Fonts"), "times.ttf", "timesbd.ttf"),
        (Path("/System/Library/Fonts/Supplemental"), "Times New Roman.ttf", "Times New Roman Bold.ttf"),
        (Path("/usr/share/fonts/truetype/liberation2"), "LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf"),
        (Path("/usr/share/fonts/liberation-serif-fonts"), "LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf"),
        (Path("/usr/share/fonts/truetype/dejavu"), "DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf"),
    )
    for folder, regular, bold in candidates:
        if (folder / regular).is_file() and (folder / bold).is_file():
            pdfmetrics.registerFont(TTFont(_REGULAR, str(folder / regular)))
            pdfmetrics.registerFont(TTFont(_BOLD, str(folder / bold)))
            return
    raise ValueError("Для кириллицы в КЭ установите Times New Roman, Liberation Serif или DejaVu Serif.")


def _text(canvas: Canvas, x: float, y: float, value: str, size: float, *,
          bold: bool = False, max_width: float | None = None) -> None:
    font = _BOLD if bold else _REGULAR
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
        if line and pdfmetrics.stringWidth(candidate, _REGULAR, size) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    if line:
        lines.append(line)
    return lines


def _rectangle(canvas: Canvas, panel: _Panel, fill=None) -> None:
    if fill is not None:
        canvas.setFillColor(fill)
    canvas.setStrokeColor(black)
    canvas.setLineWidth(.5)
    canvas.rect(panel.x, panel.y, panel.width, panel.height, fill=int(fill is not None))


def _header(canvas: Canvas, form: SheetForm, plan: SketchPlan, scale_label: str) -> None:
    width, height = form.page_size
    y = height - form.top - form.heading_size
    _text(canvas, form.left, y, form.title, form.heading_size, bold=True)
    label = f"КЭ-{plan.operation.number}"
    _text(canvas, width - form.right - pdfmetrics.stringWidth(label, _BOLD, form.heading_size),
          y, label, form.heading_size, bold=True)
    transitions = ", ".join(f"{index:02} ({step.transition_code})" for index, step in enumerate(plan.transitions, 1))
    metadata = (f"Деталь {plan.part_id}    № операции {plan.operation.number} ({plan.operation.operation_code})"
                f"    № перехода {transitions}    Масштаб {scale_label}")
    _text(canvas, form.left, y - 23, metadata, form.normal_size, max_width=width - form.left - form.right)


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
    canvas.setLineWidth(.28)
    x = panel.x - panel.height
    while x < panel.right:
        canvas.line(x, panel.y, x + panel.height, panel.top)
        x += 4.8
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


def _cut(canvas: Canvas, endpoints: tuple[Point, Point]) -> None:
    first, last = endpoints
    dx, dy = last[0] - first[0], last[1] - first[1]
    length = hypot(dx, dy)
    if length < .01:
        return
    unit = (dx / length, dy / length)
    first = (first[0] - 8 * unit[0], first[1] - 8 * unit[1])
    last = (last[0] + 8 * unit[0], last[1] + 8 * unit[1])
    canvas.saveState()
    canvas.setStrokeColor(black)
    canvas.setLineWidth(.45)
    canvas.setDash([9, 2, 1, 2])
    canvas.line(*first, *last)
    canvas.setDash()
    direction = (-unit[1], unit[0])
    canvas.setFillColor(black)
    for index, (x, y) in enumerate((first, last)):
        tail = x - direction[0] * 10, y - direction[1] * 10
        canvas.line(x, y, *tail)
        _arrow(canvas, (x, y), tail)
        label_width = pdfmetrics.stringWidth("А", _BOLD, 8.5)
        label_x = tail[0] + 3 if index else tail[0] - 3 - label_width
        _text(canvas, label_x, tail[1] - 2, "А", 8.5, bold=True)
    canvas.restoreState()


def _dimension(canvas: Canvas, mark: Distance, panel: _Panel, transform) -> None:
    a, b = transform(mark.start), transform(mark.end)
    horizontal = mark.axis == "x"
    i, j = (0, 1) if horizontal else (1, 0)
    if abs(a[i] - b[i]) < 1:
        return
    sign = 1 if mark.side == "max" else -1
    outer = (max(a[j], b[j]) if sign == 1 else min(a[j], b[j])) + 15 * sign
    ends = ((a[0], outer), (b[0], outer)) if horizontal else ((outer, a[1]), (outer, b[1]))
    canvas.saveState()
    canvas.setStrokeColor(black)
    canvas.setFillColor(black)
    canvas.setLineWidth(.38)
    for point, end in zip((a, b), ends, strict=True):
        extended = (end[0], end[1] + 3 * sign) if horizontal else (end[0] + 3 * sign, end[1])
        canvas.line(*point, *extended)
    canvas.line(*ends[0], *ends[1])
    _arrow(canvas, ends[0], ends[1])
    _arrow(canvas, ends[1], ends[0])
    nominal, _, deviation = mark.label.rpartition(" ")
    upper, slash, lower = deviation.partition("/")
    stacked = horizontal and bool(nominal and slash)
    nominal_width = pdfmetrics.stringWidth(nominal, _REGULAR, 10)
    width = (nominal_width + 2 + max(pdfmetrics.stringWidth(part, _REGULAR, 7.2) for part in (upper, lower))
             if stacked else pdfmetrics.stringWidth(mark.label, _REGULAR, 10))
    if horizontal:
        x, y = (a[0] + b[0] - width) / 2, outer + 3.5
    else:
        outside_left = outer - width - 4
        x = outside_left if sign < 0 and outside_left > panel.x + 4 else outer + 4
        y = (a[1] + b[1]) / 2 - 3
    canvas.setFillColor(white)
    canvas.rect(x - 1.5, y - 1.4, width + 3, 12, stroke=0, fill=1)
    if stacked:
        _text(canvas, x, y + 1, nominal, 10)
        _text(canvas, x + nominal_width + 2, y + 5.1, upper, 7.2)
        _text(canvas, x + nominal_width + 2, y - .1, lower, 7.2)
    else:
        _text(canvas, x, y, mark.label, 10)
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
            width = pdfmetrics.stringWidth(label, _REGULAR, 10)
            y = min(top, max(panel.y + 33, ay + 20))
            top = y - 19
            x = panel.x + 6 if side == "left" else panel.right - 6 - width
            knee = x + width + 4 if side == "left" else x - 4
            canvas.setStrokeColor(black)
            canvas.setFillColor(black)
            canvas.setLineWidth(.42)
            canvas.line(ax, ay, knee, y - 4)
            canvas.line(knee, y - 4, x if side == "left" else x + width, y - 4)
            canvas.circle(ax, ay, 1.5, stroke=0, fill=1)
            canvas.setFillColor(white)
            canvas.rect(x - 1.5, y - 1, width + 3, 10, stroke=0, fill=1)
            _text(canvas, x, y, label, 10)


def _measurements(plan: SketchPlan, view: SheetView, *, section: bool) -> tuple[Leader | Distance, ...]:
    if view.annotations:
        return view.annotations
    bounds = _bounds(view.geometry.highlighted)
    if bounds is None:
        return ()
    left, bottom, right, top = bounds
    middle_y = (bottom + top) / 2
    values = {item.role: item.value for item in plan.dimensions}
    result: list[Leader | Distance] = []
    if plan.operation.operation_code == "OP40" and not section:
        diameters = {item.requirement.feature_id: item.value for item in plan.dimensions if item.role == "diameter"}
        for feature in plan.features:
            value = diameters.get(feature.feature_id)
            if not value or not feature.center_mm or not feature.diameter_mm:
                continue
            x, y = view.geometry.frame.project(feature.center_mm)
            side = "left" if x < (left + right) / 2 else "right"
            near = x + feature.diameter_mm / 2 * (-1 if side == "left" else 1), y
            anchor = min((p for path in view.geometry.highlighted for p in path),
                         key=lambda p: hypot(p[0] - near[0], p[1] - near[1]))
            result.append(Leader(anchor, f"{feature.feature_id}  {value}", side))
        return tuple(result)
    if section:
        if len(plan.features) == 1 and (value := values.get("diameter")):
            result.append(Distance((left, top), (right, top), value, "x"))
        if value := values.get("depth"):
            result.append(Distance((right, bottom), (right, top), value, "y"))
        if value := values.get("z"):
            result.append(Distance((left, bottom), (left, top), value, "y", "min"))
    else:
        if value := values.get("width"):
            result.append(Distance((left, top), (right, top), value, "x"))
        if value := values.get("length"):
            result.append(Distance((left, bottom), (left, top), value, "y", "min"))
        if len(plan.features) == 1:
            feature = plan.features[0]
            if feature.diameter_mm or not result:
                anchor = min((p for path in view.geometry.highlighted for p in path),
                             key=lambda p: hypot(p[0] - right, p[1] - middle_y))
                result.append(Leader(anchor, feature.feature_id))
            if value := values.get("radius"):
                anchor = min((p for path in view.geometry.highlighted for p in path),
                             key=lambda p: hypot(p[0] - right, p[1] - top))
                result.append(Leader(anchor, value, "right"))
    return tuple(result)


def _view_bounds(view: SheetView) -> tuple[float, float, float, float]:
    bounds = _bounds(view.geometry.paths + view.geometry.material)
    if bounds is None:
        raise ValueError(f"Для вида «{view.title}» нет линий модели STEP.")
    return bounds


def _shared_scale(panels: tuple[_Panel, ...], views: tuple[SheetView, ...]) -> tuple[float, str]:
    fits = []
    for panel, view in zip(panels, views, strict=True):
        x1, y1, x2, y2 = _view_bounds(view)
        fits.append(min((panel.width - 34) / max(x2 - x1, .01),
                        (panel.height - 40) / max(y2 - y1, .01)) / mm)
    fit = min(fits)
    if fit < _SCALES[-1][0]:
        denominator = 10 ** len(str(int(1 / fit)))
        return mm / denominator, f"1:{denominator}"
    scale, label = next((ratio, label) for ratio, label in _SCALES if ratio <= fit)
    return scale * mm, label


def _draw_view(canvas: Canvas, panel: _Panel, view: SheetView, plan: SketchPlan,
               scale: float, *, section: bool) -> None:
    geometry = view.geometry
    low_x, low_y, high_x, high_y = _view_bounds(view)
    width, height = high_x - low_x, high_y - low_y
    sx = panel.x + (panel.width - width * scale) / 2
    sy = panel.y + (panel.height - height * scale) / 2 - 2

    def transform(point: Point) -> Point:
        return sx + (point[0] - low_x) * scale, sy + (point[1] - low_y) * scale

    heading = pdfmetrics.stringWidth(view.title, _REGULAR, 11)
    _text(canvas, panel.x + (panel.width - heading) / 2, panel.top - 12, view.title, 11)
    _hatch(canvas, geometry.material, panel, transform)
    canvas.setStrokeColor(black)
    canvas.setLineWidth(.75)
    canvas.setLineJoin(1)
    for path in geometry.paths:
        _polyline(canvas, path, transform=transform)
    canvas.setLineWidth(1.6)
    for path in geometry.highlighted:
        _polyline(canvas, path, transform=transform)
    if view.cut:
        _cut(canvas, (transform(view.cut[0]), transform(view.cut[1])))
    marks = _measurements(plan, view, section=section)
    for mark in marks:
        if isinstance(mark, Distance):
            _dimension(canvas, mark, panel, transform)
    _leaders(canvas, [mark for mark in marks if isinstance(mark, Leader)], panel, transform)


def _notes(plan: SketchPlan, operation_card: str, width: float, size: float) -> list[str]:
    setup = " ".join(dict.fromkeys(step.setup for step in plan.transitions)) or plan.operation.setup
    lines = _wrap(f"Связанная ОК ОК-{plan.operation.number} ({operation_card}). {plan.operation_name}.", size, width)
    lines += _wrap(f"Базы и закрепление. {setup}", size, width)
    lines.append("Примечание. Линейные размеры в мм. Требования к показанным поверхностям по A02.")
    for feature in plan.features:
        requirements = []
        for dimension in plan.dimensions:
            requirement = dimension.requirement
            if requirement.feature_id != feature.feature_id:
                continue
            bases = requirement.datum_ids
            datum = (f" от базы {bases[0]}" if len(bases) == 1
                     else f" от баз {', '.join(bases)}" if bases else "")
            label = dimension.label[:1].lower() + dimension.label[1:]
            requirements.append(f"{label} {dimension.value}{datum} ({requirement.requirement_id})")
        if requirements:
            lines += _wrap(f"{feature.feature_id}. {', '.join(requirements)}.", size, width)
    return lines


def _finish_page(canvas: Canvas, form: SheetForm) -> None:
    label = str(canvas.getPageNumber())
    width = pdfmetrics.stringWidth(label, _REGULAR, 10)
    _text(canvas, (form.page_size[0] - width) / 2, form.footer, label, 10)
    canvas.showPage()


def write_sheet(path: Path, *, form: SheetForm, plan: SketchPlan,
                views: tuple[SheetView, ...], operation_card: str) -> None:
    """Заполняет общую рамку поля эскиза по выданной учебной форме."""
    if not 1 <= len(views) <= 2:
        raise ValueError("Для карты эскизов нужен один вид или вид и сечение.")
    _register_fonts()
    width, height = form.page_size
    body_width = width - form.left - form.right
    field_width = min(form.field_width, body_width)
    x = form.left + (body_width - field_width) / 2
    field_top = height - form.top - form.heading_size - 38
    strip_height = form.normal_size + 7
    drawing_height = max(form.field_min_height, min(275, field_top - strip_height - form.bottom - 110))
    field = _Panel(x, field_top - strip_height - drawing_height, field_width, drawing_height)
    view_width = (field.width - 12) / len(views)
    panels = tuple(_Panel(x + 6 + i * view_width, field.y + 20, view_width, drawing_height - 30)
                   for i in range(len(views)))
    scale, scale_label = _shared_scale(panels, views)
    canvas = Canvas(str(path), pagesize=form.page_size, pageCompression=1, invariant=1)
    canvas.setTitle(f"КЭ-{plan.operation.number} {plan.part_id} | {plan.operation_name}")
    _header(canvas, form, plan, scale_label)
    fill = HexColor(f"#{form.field_fill}") if form.field_fill else None
    _rectangle(canvas, _Panel(x, field.top, field.width, strip_height), fill)
    _text(canvas, x + 6, field.top + 5.5, form.field_title, form.normal_size, bold=True)
    _rectangle(canvas, field)
    for index, (panel, view) in enumerate(zip(panels, views, strict=True)):
        _draw_view(canvas, panel, view, plan, scale, section=bool(index))
    canvas.setLineWidth(1.6)
    canvas.line(x + 10, field.y + 10.5, x + 28, field.y + 10.5)
    _text(canvas, x + 34, field.y + 7, f"Обрабатываемая поверхность. {plan.surface_description}.",
          10.5, max_width=field.width - 45)
    note_size = 11.5
    y = field.y - 19
    for line in _notes(plan, operation_card, body_width, note_size):
        if y < form.bottom:
            _finish_page(canvas, form)
            _header(canvas, form, plan, scale_label)
            _text(canvas, form.left, field_top - 2, "Примечание (продолжение)", form.normal_size, bold=True)
            y = field_top - 23
        _text(canvas, form.left, y, line, note_size, max_width=body_width)
        y -= 15
    _finish_page(canvas, form)
    canvas.save()
