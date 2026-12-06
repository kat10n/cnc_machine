"""Векторный альбомный лист карты эскизов для операций из комплекта A07_01."""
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


def _frame(canvas: Canvas, plan: SketchPlan, filename: str, pages: int, scale: str, drawing_name: str) -> None:
    # Form coordinates are in millimetres from the upper left of the sheet.
    height = landscape(A4)[1]
    def line(x1, y1, x2, y2):
        canvas.line(x1 * mm, height - y1 * mm, x2 * mm, height - y2 * mm)

    def label(x, y, value, width, size=9):
        _text(canvas, x * mm, height - y * mm, value, size, max_width=width * mm)

    canvas.setStrokeColor(black)
    canvas.setLineWidth(.9)
    canvas.rect(5 * mm, 5 * mm, 287 * mm, 185 * mm)
    canvas.setLineWidth(.45)
    for y in (28, 41, 50, 196):
        line(5, y, 292, y)
    for x in (154, 214, 261, 277):
        line(x, 20, x, 28)
    for x in (102, 143, 203, 245):
        line(x, 28, x, 41)
    for x in (28, 65, 102, 248, 271):
        line(x, 196, x, 205)
    for x in (28, 65, 102):
        line(x, 28, x, 50)
    for y in (32, 36, 45):
        line(5, y, 102, y)
    for x in (258, 272):
        line(x, 41, x, 50)
    for left, right, top, columns in ((5, 81, 8, (23, 45, 65)),
                                       (131, 211, 12, (142, 175)),
                                       (211, 292, 4, (221, 256, 277))):
        for x in (left, *columns, right):
            line(x, top, x, 20)
        for y in range(top, 20, 4):
            line(left, y, right, y)
    for y, name in ((11, "Дубл."), (15, "Взам."), (19, "Подл."), (31, "Разраб."), (49, "Н. контр.")):
        label(6, y, name, 20, 7)
    label(88, 12, "ГОСТ 3.1105-2011", 40)
    label(88, 17, "Форма 7", 40)
    label(146, 36, plan.part_id, 54, 11)
    label(262, 26, str(canvas.getPageNumber()), 12)
    label(279, 26, str(pages), 11)
    label(114, 47, drawing_name, 130)
    label(259, 47, plan.operation.workstation_id, 12)
    label(274, 47, plan.operation.number, 16)
    label(10, 57, f"Операция {plan.operation.number}. {plan.operation_name}", 236, 12)
    label(256, 57, f"М {scale}", 33, 12)
    label(6, 202, "КЭ", 20)
    label(29, 202, "Карта эскизов", 35)
    label(249, 202, filename, 21, 7)
    label(272, 202, plan.revision, 18, 7)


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
        canvas.translate(outer - 3, (a[1] + b[1]) / 2)
        canvas.rotate(90)
        x, y = -width / 2, 0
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
        if plan.operation.operation_code == "OP30" and (value := values.get("roughness")):
            result.append(Leader(((left + right) / 2, bottom), f"Ra {value}", "left"))
        if value := values.get("depth"):
            result.append(Distance((right, bottom), (right, top), value, "y"))
        if value := values.get("z"):
            result.append(Distance((left, bottom), (left, top), value, "y", "min"))
    else:
        if plan.operation.operation_code == "OP30" and len(plan.features) == 1:
            outer_left, outer_bottom, outer_right, _ = _view_bounds(view)
            cx, cy = (left + right) / 2, (bottom + top) / 2
            # Only dimension from an outline edge when A02 and STEP agree on that origin.
            for dim in plan.dimensions:
                nominal = dim.requirement.nominal
                if dim.role == "x" and dim.requirement.datum_ids and abs(cx - outer_left - nominal) < .02:
                    result.append(Distance((outer_left, outer_bottom), (cx, cy), dim.value, "x", "min"))
                if dim.role == "y" and dim.requirement.datum_ids and abs(cy - outer_bottom - nominal) < .02:
                    result.append(Distance((outer_right, outer_bottom), (cx, cy), dim.value, "y"))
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


def write_sheet(path: Path, *, form: SheetForm, plan: SketchPlan,
                views: tuple[SheetView, ...], operation_card: str, drawing_name: str = "") -> None:
    """Рисует виды и размеры операции на альбомном листе карты эскизов."""
    if not 1 <= len(views) <= 2:
        raise ValueError("Для карты эскизов нужен один вид или вид и сечение.")
    _register_fonts()
    size = landscape(A4)
    panel_width = 279 * mm / len(views)
    panels = tuple(_Panel(9 * mm + i * panel_width, 44 * mm, panel_width, 105 * mm)
                   for i in range(len(views)))
    scale, scale_label = _shared_scale(panels, views)
    notes = _notes(plan, operation_card, 277 * mm, 9)
    pages = [notes[:7]]
    for offset in range(7, len(notes), 30):
        pages.append(notes[offset:offset + 30])
    canvas = Canvas(str(path), pagesize=size, pageCompression=1, invariant=1)
    canvas.setTitle(f"{form.title} · {plan.part_id} · {plan.operation.number}")
    for index, lines in enumerate(pages):
        _frame(canvas, plan, path.name, len(pages), scale_label, drawing_name)
        y = 142 * mm
        if index == 0:
            for i, (panel, view) in enumerate(zip(panels, views, strict=True)):
                _draw_view(canvas, panel, view, plan, scale, section=bool(i))
            y = 38 * mm
        for line in lines:
            _text(canvas, 10 * mm, y, line, 9, max_width=277 * mm)
            y -= 10.5
        canvas.showPage()
    canvas.save()
