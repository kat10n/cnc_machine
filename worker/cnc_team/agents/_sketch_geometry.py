"""Проекции и сечения STEP на CPU через Open CASCADE."""
from dataclasses import dataclass
from math import dist, isclose, pi
import re

from OCP.BRep import BRep_Builder, BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.BRepAlgoAPI import BRepAlgoAPI_Defeaturing, BRepAlgoAPI_Section
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.GeomAbs import GeomAbs_CurveType
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from OCP.TopAbs import TopAbs_ShapeEnum
from OCP.TopoDS import TopoDS, TopoDS_Compound
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt

from ._occt_solid import Solid, _explore


Point = tuple[float, float]
Point3 = tuple[float, float, float]
Polyline = tuple[Point, ...]
_CURVE_ERROR_MM = 0.01
_MATCH_MM = 0.035
_JOIN_MM = 0.002


@dataclass(frozen=True)
class ViewFrame:
    origin: Point3
    u: Point3
    v: Point3

    @property
    def normal(self) -> Point3:
        x, y, z = self.u
        a, b, c = self.v
        return y * c - z * b, z * a - x * c, x * b - y * a

    def project(self, point: Point3) -> Point:
        dx, dy, dz = (p - o for p, o in zip(point, self.origin, strict=True))
        u, v = self.u, self.v
        return dx * u[0] + dy * u[1] + dz * u[2], dx * v[0] + dy * v[1] + dz * v[2]


@dataclass(frozen=True)
class SketchView:
    paths: tuple[Polyline, ...]
    highlighted: tuple[Polyline, ...]
    material: tuple[Polyline, ...]
    frame: ViewFrame


def _paths(shape, project) -> tuple[Polyline, ...]:
    if shape.IsNull():
        return ()
    paths = []
    for item in _explore(shape, TopAbs_ShapeEnum.TopAbs_EDGE):
        edge = TopoDS.Edge(item)
        if BRep_Tool.Degenerated_s(edge):
            continue
        curve = BRepAdaptor_Curve(edge)
        if curve.GetType() == GeomAbs_CurveType.GeomAbs_Line:
            points = (curve.Value(curve.FirstParameter()), curve.Value(curve.LastParameter()))
        else:
            samples = GCPnts_QuasiUniformDeflection(curve, _CURVE_ERROR_MM)
            if not samples.IsDone():
                raise ValueError("Не удалось построить контур одного из рёбер STEP.")
            points = (samples.Value(i) for i in range(1, samples.NbPoints() + 1))
        line = []
        for p in points:
            point = project(p.Coord())
            if not line or dist(line[-1], point) > 1e-7:
                line.append(point)
        if len(line) >= 2:
            paths.append(tuple(line))
    return tuple(dict.fromkeys(min(line, line[::-1]) for line in paths))


def _section(shape, frame: ViewFrame):
    section = BRepAlgoAPI_Section(shape, gp_Pln(gp_Pnt(*frame.origin), gp_Dir(*frame.normal)))
    if not section.IsDone():
        raise ValueError("Open CASCADE не смог построить сечение A01.")
    return section.Shape()


def _loops(paths: tuple[Polyline, ...]) -> tuple[Polyline, ...]:
    remaining = list(paths)
    closed = []
    while remaining:
        chain = list(remaining.pop())
        while dist(chain[0], chain[-1]) > _JOIN_MM:
            end = chain[-1]
            match = next((i for i, path in enumerate(remaining)
                          if dist(end, path[0]) <= _JOIN_MM or dist(end, path[-1]) <= _JOIN_MM), None)
            if match is None:
                break
            path = remaining.pop(match)
            chain.extend((path if dist(end, path[0]) <= _JOIN_MM else path[::-1])[1:])
        if len(chain) > 3 and dist(chain[0], chain[-1]) <= _JOIN_MM:
            chain[-1] = chain[0]
            closed.append(tuple(chain))
    return tuple(closed)


def _near_segment(point: Point, a: Point, b: Point) -> bool:
    if not (min(a[0], b[0]) - _MATCH_MM <= point[0] <= max(a[0], b[0]) + _MATCH_MM
            and min(a[1], b[1]) - _MATCH_MM <= point[1] <= max(a[1], b[1]) + _MATCH_MM):
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    factor = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / (dx * dx + dy * dy)
    factor = min(1.0, max(0.0, factor))
    return dist(point, (a[0] + factor * dx, a[1] + factor * dy)) <= _MATCH_MM


def _visible_targets(paths: tuple[Polyline, ...], targets: tuple[Polyline, ...]) -> tuple[Polyline, ...]:
    segments = tuple((a, b) for line in targets for a, b in zip(line, line[1:]))
    return tuple(path for path in paths if all(
        any(_near_segment(point, a, b) for a, b in segments)
        for point in (path[0], path[len(path) // 2], path[-1],
                      ((path[0][0] + path[1][0]) / 2, (path[0][1] + path[1][1]) / 2))
    ))


class SketchGeometry:
    def __init__(self, step_bytes: bytes):
        self.solid = Solid(step_bytes)
        self.bounds = self.solid.box

    def _target_faces(self, locators: tuple[str, ...]):
        labels = {label for text in locators for label in re.findall(r"#(\d+)", text)}
        faces = TopoDS_Compound()
        builder = BRep_Builder()
        builder.MakeCompound(faces)
        for locator, face in self.solid.topological_faces:
            match = re.match(r"грань #(\d+)", locator)
            if locator in locators or (match and match[1] in labels):
                builder.Add(faces, face)
        return faces

    def before_drilling(self, holes):
        if not holes:
            return self.solid.shape
        removal = BRepAlgoAPI_Defeaturing()
        removal.SetShape(self.solid.shape)
        faces = dict(self.solid.topological_faces)
        expected_gain = 0.0
        for hole in holes:
            face = faces.get(hole.source.locator)
            if face is None:
                raise ValueError(f"Не удалось восстановить заготовку до сверления {hole.feature_id}.")
            removal.AddFaceToRemove(face)
            expected_gain += pi * (hole.diameter_mm / 2) ** 2 * hole.depth_mm
        removal.Build()
        if not removal.IsDone() or not all(removal.IsDeleted(faces[h.source.locator]) for h in holes):
            raise ValueError("Не удалось восстановить тело до сверления по маршруту.")
        result = removal.Shape()
        before, after = GProp_GProps(), GProp_GProps()
        BRepGProp.VolumeProperties_s(self.solid.shape, before)
        BRepGProp.VolumeProperties_s(result, after)
        if (not BRepCheck_Analyzer(result).IsValid() or
                not isclose(after.Mass() - before.Mass(), expected_gain, rel_tol=1e-6, abs_tol=.001)):
            raise ValueError("Объём восстановленной заготовки расходится с геометрией сквозных отверстий.")
        return result

    def projection(self, frame: ViewFrame, face_locators: tuple[str, ...] = (), *, workpiece=None) -> SketchView:
        algo = HLRBRep_Algo()
        algo.Add(self.solid.shape if workpiece is None else workpiece)
        algo.Projector(HLRAlgo_Projector(gp_Ax2(gp_Pnt(*frame.origin), gp_Dir(*frame.normal), gp_Dir(*frame.u))))
        algo.Update()
        algo.Hide()
        visible = HLRBRep_HLRToShape(algo)

        def plane_xy(point: Point3) -> Point:
            return point[0], point[1]

        paths = tuple(dict.fromkeys(
            line for shape in (visible.VCompound(), visible.OutLineVCompound()) for line in _paths(shape, plane_xy)
        ))
        targets = _paths(self._target_faces(face_locators), frame.project)
        return SketchView(paths, _visible_targets(paths, targets), (), frame)

    def section(self, frame: ViewFrame, face_locators: tuple[str, ...] = (), *, workpiece=None) -> SketchView:
        shape = self.solid.shape if workpiece is None else workpiece
        paths = _paths(_section(shape, frame), frame.project)
        faces = self._target_faces(face_locators)
        targets = _paths(_section(faces, frame), frame.project) if faces.NbChildren() else ()
        return SketchView(paths, _visible_targets(paths, targets), _loops(paths), frame)
