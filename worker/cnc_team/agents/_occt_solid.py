"""Transfer one STEP solid to millimetres and expose its bounded B-rep faces."""
from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import re

from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepGProp import BRepGProp
from OCP.GeomAbs import GeomAbs_SurfaceType
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_ReturnStatus
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_Orientation, TopAbs_ShapeEnum, TopAbs_State
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as EdgeMap
from OCP.gp import gp_Pnt

Point = tuple[float, float, float]
Box = tuple[float, float, float, float, float, float]


@dataclass(frozen=True)
class Face:
    surface: str
    locator: str
    box: Box
    edges: frozenset[int]
    origin: Point | None = None
    axis: Point | None = None
    radius: float | None = None
    area: float = 0
    inward: bool = False


def _explore(shape, kind):
    iterator = TopExp_Explorer(shape, kind)
    while iterator.More():
        yield iterator.Current()
        iterator.Next()


def _bounds(shape):
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid() or box.IsOpen():
        raise ValueError("A01: у геометрии нет конечных габаритов.")
    return (*box.CornerMin().Coord(), *box.CornerMax().Coord())


class _StepAddresses:
    """Map transferred B-reps back to original Part 21 instance labels."""

    def __init__(self, reader, data):
        self.reader = reader
        self.model = reader.StepModel()
        # OCCT 8 can return 0 from IdentLabel even for transferred faces. The
        # exchange model preserves the record order, while #IDs may be sparse
        # or out of order. Parse only addresses here. OCCT owns all geometry.
        bare = re.sub(rb"/\*.*?\*/|'(?:''|[^'])*'", b"''", data, flags=re.S)
        records = [(int(m[1]), m[2].strip()) for m in re.finditer(rb"#(\d+)\s*=([^;]*);", bare)]
        self.records = dict(records)
        self.labels = {}
        if len(self.records) == len(records) == self.model.NbEntities():
            for i, (label, _) in enumerate(records, start=1):
                self.labels[self.model.Value(i)] = label

    def label(self, entity):
        label = self.model.IdentLabel(entity) or self.labels.get(entity)
        record = self.records.get(label, b"")
        step_name = record.partition(b"(")[0].strip().replace(b"_", b"").upper()
        actual = type(entity).__name__.rsplit("_", 1)[-1].upper().encode("ascii")
        return label if step_name and step_name == actual else None

    def source(self, shape, fallback):
        entity = self.reader.WS().TransferReader().EntityFromShapeResult(shape, 1)
        if entity is None:
            return fallback
        label = self.label(entity)
        if not label:
            return fallback
        if hasattr(entity, "FaceGeometry"):
            surface_label = self.label(entity.FaceGeometry())
            bounds = [self.label(entity.BoundsValue(i)) for i in range(1, entity.NbBounds() + 1)]
            raw_refs = [int(v) for v in re.findall(rb"#(\d+)", self.records[label])]
            if not surface_label or raw_refs != [*bounds, surface_label]:
                return fallback
            return f"грань #{label}, поверхность #{surface_label}"
        return f"STEP #{label}"


class Solid:
    def __init__(self, data: bytes):
        reader = STEPControl_Reader()
        if reader.ReadStream("A01.step", BytesIO(data)) != IFSelect_ReturnStatus.IFSelect_RetDone:
            raise ValueError("A01: Open CASCADE не смог прочитать STEP.")
        reader.SetSystemLengthUnit(1.0)
        if not reader.TransferRoots():
            raise ValueError("A01: при переносе STEP не найдено тело.")
        shape = reader.OneShape()
        solids = list(_explore(shape, TopAbs_ShapeEnum.TopAbs_SOLID))
        if len(solids) != 1:
            raise ValueError(f"A01: требуется одно твёрдое тело, найдено {len(solids)}.")
        if TopExp_Explorer(shape, TopAbs_ShapeEnum.TopAbs_FACE, TopAbs_ShapeEnum.TopAbs_SOLID).More():
            raise ValueError("A01: кроме твёрдого тела найдены отдельные поверхности. "
                             "Уточните состав детали или передайте одну замкнутую модель.")
        solid = TopoDS.Solid(solids[0])
        if not BRepCheck_Analyzer(solid).IsValid():
            raise ValueError("A01: требуется сверка целостности топологии STEP.")
        self.shape = solid
        self.box = _bounds(solid)
        addresses = _StepAddresses(reader, data)
        self.locator = addresses.source(solid, "твёрдое тело 1 при переносе STEP")
        self.classifier = BRepClass3d_SolidClassifier(solid)
        # FindIndex ignores edge orientation: the same trim shared by two faces
        # gets one key, including the reversed use at a neighbouring face.
        edges = EdgeMap()
        TopExp.MapShapes_s(solid, TopAbs_ShapeEnum.TopAbs_EDGE, edges)
        self.faces = []
        self.topological_faces = []
        for index, item in enumerate(_explore(solid, TopAbs_ShapeEnum.TopAbs_FACE), start=1):
            face = TopoDS.Face(item)
            surface = BRepAdaptor_Surface(face, True)
            kind = surface.GetType()
            edge_ids = frozenset(edges.FindIndex(e) for e in _explore(face, TopAbs_ShapeEnum.TopAbs_EDGE))
            locator = addresses.source(face, f"грань B-rep {index} при переносе STEP")
            self.topological_faces.append((locator, face))
            common = dict(locator=locator, box=_bounds(face), edges=edge_ids)
            if kind == GeomAbs_SurfaceType.GeomAbs_Plane:
                plane = surface.Plane()
                normal = plane.Axis().Direction().Coord()
                if face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED:
                    normal = tuple(-v for v in normal)
                self.faces.append(Face("plane", **common, origin=plane.Location().Coord(), axis=normal))
            elif kind == GeomAbs_SurfaceType.GeomAbs_Cylinder:
                cylinder = surface.Cylinder()
                properties = GProp_GProps()
                BRepGProp.SurfaceProperties_s(face, properties)
                reversed_face = face.Orientation() == TopAbs_Orientation.TopAbs_REVERSED
                inward = reversed_face == cylinder.Position().Direct()
                self.faces.append(Face("cylinder", **common, radius=cylinder.Radius(), inward=inward,
                                       origin=cylinder.Location().Coord(),
                                       axis=cylinder.Axis().Direction().Coord(), area=properties.Mass()))
            else:
                self.faces.append(Face("other", **common))

    def in_void(self, x: float, y: float, z: float) -> bool:
        self.classifier.Perform(gp_Pnt(x, y, z), 1e-7)
        return self.classifier.State() == TopAbs_State.TopAbs_OUT
