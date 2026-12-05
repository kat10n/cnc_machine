"""Распознавание элементов призматической детали по граням STEP, до чтения A02."""
from __future__ import annotations

from dataclasses import dataclass
from math import isclose, pi

# This is a numerical tolerance on the transferred solid in mm, independent of
# dimensional tolerances specified by the drawing for the manufactured part.
EPS = 1e-5
Point = tuple[float, float, float]


@dataclass(frozen=True)
class Candidate:
    family: str
    kind: str
    side: str
    locator: str
    center_mm: Point
    axis: Point | None = None
    diameter_mm: float | None = None
    depth_mm: float | None = None
    through: bool | None = None
    dimensions_mm: tuple[float, ...] | None = None
    corner_radius_mm: float | None = None
    min_corner_radius_mm: float | None = None


@dataclass(frozen=True)
class StepGeometry:
    bounds_mm: Point
    candidates: tuple[Candidate, ...]
    questions: tuple[str, ...]


def _close(a, b):
    return abs(a - b) <= EPS


def _size(box):
    return tuple(round(box[i + 3] - box[i], 8) for i in range(3))


def _middle(box):
    return tuple(round((box[i] + box[i + 3]) / 2, 8) for i in range(3))


def _axis_index(normal):
    if normal:
        for i, component in enumerate(normal):
            if abs(abs(component) - 1) < 1e-10 and all(abs(v) < 1e-8 for j, v in enumerate(normal) if j != i):
                return i
    return None


def _locators(faces):
    return "; ".join(dict.fromkeys(f.locator for f in faces))


@dataclass
class Bore:
    axis: int
    origin: Point
    radius: float
    low: float
    high: float
    faces: list

    def coaxial(self, axis, origin):
        return self.axis == axis and all(_close(self.origin[i], origin[i]) for i in range(3) if i != axis)


def _point_at(origin, axis, value):
    return tuple(value if i == axis else coord for i, coord in enumerate(origin))


def _bore_bands(solid):
    groups = []
    for face in solid.faces:
        axis = _axis_index(face.axis)
        if face.surface != "cylinder" or not face.inward or axis is None:
            continue
        low, high = face.box[axis], face.box[axis + 3]
        group = next((g for g in groups if g.coaxial(axis, face.origin) and _close(g.radius, face.radius)
                      and _close(g.low, low) and _close(g.high, high)), None)
        if group is None:
            group = Bore(axis, face.origin, face.radius, low, high, [])
            groups.append(group)
        group.faces.append(face)
    bores = []
    for group in groups:
        # Boundaries belong to a solid validated by the CAD kernel. A quarter
        # cylinder has only a quarter of the surface area of the complete band.
        height = group.high - group.low
        complete_area = 2 * pi * group.radius * height
        if height <= EPS or not isclose(sum(f.area for f in group.faces), complete_area,
                                       rel_tol=1e-6, abs_tol=EPS * group.radius):
            continue
        if solid.in_void(*_point_at(group.origin, group.axis, (group.low + group.high) / 2)):
            bores.append(group)
    return bores


def _clear_levels(solid, origin, axis, start, end, levels):
    if end - start <= EPS:
        return True
    heights = [start, *(h for h in levels if start + EPS < h < end - EPS), end]
    return all(solid.in_void(*_point_at(origin, axis, (a + b) / 2)) for a, b in zip(heights, heights[1:]))


def _shoulder(bore, other_bores, solid):
    for smaller in other_bores:
        if smaller.radius >= bore.radius - EPS or not bore.coaxial(smaller.axis, smaller.origin):
            continue
        # A counterbore and pilot share an annular plane between the two walls.
        if _close(smaller.high, bore.low):
            level, upper = bore.low, True
        elif _close(smaller.low, bore.high):
            level, upper = bore.high, False
        else:
            continue
        wide_edges = set().union(*(f.edges for f in bore.faces))
        small_edges = set().union(*(f.edges for f in smaller.faces))
        for face in solid.faces:
            if (face.surface == "plane" and _axis_index(face.axis) == bore.axis
                    and _close(face.box[bore.axis], level) and face.edges & wide_edges and face.edges & small_edges):
                return upper, face
    return None


def _bore_candidates(solid, bores, levels, questions):
    for bore in bores:
        axis = bore.axis
        low_open = _clear_levels(solid, bore.origin, axis, solid.box[axis], bore.low, levels[axis])
        high_open = _clear_levels(solid, bore.origin, axis, bore.high, solid.box[axis + 3], levels[axis])
        if not low_open and not high_open:
            questions.append(f"Уточните доступ к замкнутой цилиндрической полости: {_locators(bore.faces)}.")
            continue
        shoulder = _shoulder(bore, bores, solid)
        locator = _locators(bore.faces)
        through = low_open and high_open
        upper = high_open
        family = "hole"
        kind = "Сквозное отверстие" if through else "Глухое отверстие"
        if shoulder:
            upper, floor = shoulder
            family, kind, through = "counterbore", "Цековка со ступенью", False
            locator += f"; уступ: {floor.locator}"
        side = "Вход сверху" if upper else "Вход снизу"
        if axis != 2:
            side = f"Вход со стороны {'XY'[axis]}{'max' if upper else 'min'}"
        # The axis origin in STEP is arbitrary. Anchor the feature on the
        # actual entry rim instead. A pilot under a counterbore has two rims.
        entry = bore.high if upper else bore.low
        yield Candidate(family, kind, side, locator, tuple(round(v, 8) for v in _point_at(bore.origin, axis, entry)),
                        _point_at((0., 0., 0.), axis, 1.), round(2 * bore.radius, 8), round(bore.high - bore.low, 8), through)


def _on_floor_boundary(wall, floor):
    axis = _axis_index(wall.axis)
    return any(_close(wall.box[axis], floor.box[i]) for i in (axis, axis + 3))


def _plane_candidates(solid, bores, levels, covered, questions):
    box = solid.box
    hole_edges = set().union(*(f.edges for b in bores for f in b.faces))
    for face in solid.faces:
        if face.surface != "plane":
            continue
        normal_axis = _axis_index(face.axis)
        if normal_axis is None:
            continue
        center = _middle(face.box)
        sign = 1 if face.axis[normal_axis] > 0 else -1
        extreme = box[normal_axis + (3 if sign > 0 else 0)]
        if _close(center[normal_axis], extreme):
            covered.add(face.locator)
            orientation = ("Верхняя" if sign > 0 else "Нижняя") if normal_axis == 2 else "Боковая"
            side = f"{orientation}, {'xyz'[normal_axis]} = {center[normal_axis]:g}"
            yield Candidate("plane", "Базовая плоскость", side, face.locator, center,
                            tuple(round(v, 8) for v in face.axis))
            continue
        # Disks and annular shoulders bound axial features. Pockets or ledges
        # may themselves have a drilled floor, so exclude only all-bore rims.
        if face.edges and face.edges <= hole_edges:
            covered.add(face.locator)
            continue
        if normal_axis != 2:
            continue
        neighbours = [f for f in solid.faces if f is not face and f.edges & face.edges]
        z = center[2]
        walls = [n for n in neighbours if (n.box[5] > z + EPS if sign > 0 else n.box[2] < z - EPS)]
        if not walls or not all(
            w.surface == "plane" and _axis_index(w.axis) in (0, 1)
            or w.surface == "cylinder" and w.inward and _axis_index(w.axis) == 2 for w in walls
        ):
            continue
        # Measure from the local rim of the adjoining walls. A boss elsewhere
        # can move the global maximum Z without making the pocket deeper.
        rims = [w.box[5] if sign > 0 else w.box[2] for w in walls]
        if not _close(min(rims), max(rims)):
            continue
        rim = rims[0]
        if not _clear_levels(solid, center, 2, min(z, rim), max(z, rim), levels):
            continue
        extents = _size(face.box)[:2]
        outer_edges = []
        for axis, label in ((0, "X"), (1, "Y")):
            if _close(face.box[axis], box[axis]):
                outer_edges.append(f"{label}min")
            if _close(face.box[axis+3], box[axis+3]):
                outer_edges.append(f"{label}max")
        if len(outer_edges) == 4:
            # The entire stock face surrounding a raised boss is not a ledge.
            continue
        flat_walls = [w for w in walls if w.surface == "plane"]
        if any(not _on_floor_boundary(wall, face) for wall in flat_walls):
            questions.append(f"Уточните обработку сложного контура или островка на дне: {face.locator}.")
            continue
        upper = sign > 0
        side = "Открыт сверху" if upper else "Открыт снизу"
        locator = _locators([face, *walls])
        depth = round(abs(rim - z), 8)
        covered.add(face.locator)
        # These bounded upright walls form the perimeter of the detected floor.
        # A tilted/freeform wall requires a separate accessibility check.
        covered.update(wall.locator for wall in walls)
        if outer_edges:
            side += ", у границ " + ", ".join(outer_edges)
            yield Candidate("ledge", "Уступ", side, locator, center, depth_mm=depth, dimensions_mm=extents)
        else:
            radii = {round(w.radius, 8) for w in walls if w.surface == "cylinder" and _axis_index(w.axis) == 2}
            # Стыкующиеся перпендикулярные стенки образуют острый внутренний угол,
            # даже когда остальные углы этого же кармана скруглены.
            sharp = any(a.edges & b.edges for a in flat_walls for b in flat_walls
                        if _axis_index(a.axis) == 0 and _axis_index(b.axis) == 1)
            corner_radius = next(iter(radii)) if len(radii) == 1 and not sharp else None
            min_radius = 0.0 if sharp else min(radii, default=None)
            kind = "Карман с плоским дном"
            if corner_radius is not None:
                kind += f" и углами R{corner_radius:g}"
            yield Candidate("pocket", kind, side, locator, center, depth_mm=depth,
                            through=False, dimensions_mm=extents, corner_radius_mm=corner_radius,
                            min_corner_radius_mm=min_radius)


def read_step(data: bytes) -> StepGeometry:
    """Read one solid in its STEP coordinate system, with all lengths in mm."""
    try:
        from ._occt_solid import Solid
    except ImportError as error:
        raise ValueError("A01: для чтения STEP установите геометрическую зависимость "
                         "cadquery-ocp-novtk из pyproject.toml.") from error
    if not data.strip():
        raise ValueError("A01: файл STEP пуст.")
    try:
        solid = Solid(data)
        bounds = _size(solid.box)
        if min(bounds) <= EPS:
            raise ValueError("A01: у детали отсутствует один из трёх габаритов.")
        levels = [sorted({v for f in solid.faces for v in (f.box[i], f.box[i + 3])}) for i in range(3)]
        body = Candidate("body", "Наружный габарит", "Готовая деталь", solid.locator,
                         _middle(solid.box), dimensions_mm=bounds)
        bores = _bore_bands(solid)
        questions = []
        covered = {face.locator for bore in bores for face in bore.faces}
        candidates = (body, *_plane_candidates(solid, bores, levels[2], covered, questions),
                      *_bore_candidates(solid, bores, levels, questions))
        unresolved = [face for face in solid.faces if face.locator not in covered]
        if unresolved:
            questions.append(
                "Уточните тип и сторону обработки граней вне распознанного семейства: "
                + _locators(unresolved) + "."
            )
        return StepGeometry(bounds, candidates, tuple(questions))
    except RuntimeError as error:
        raise ValueError(f"A01: ошибка переноса геометрии Open CASCADE: {error}") from error
