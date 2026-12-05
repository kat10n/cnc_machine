/* The original A01 stays untouched. Presentation styles on an in-memory copy
 * let OCCT identify the exact bounded faces cited by the geometry agent. */
function withFaceStyles(bytes, features) {
  const wanted = new Map();
  for (const feature of features) {
    for (const id of feature.faces) {
      if (!wanted.has(id)) wanted.set(id, []);
      wanted.get(id).push(feature.id);
    }
  }
  const empty = { bytes, groups: new Map() };
  if (!wanted.size) return empty;
  const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  // Existing presentation styles and assemblies keep their original display.
  const reps = [
    ...text.matchAll(/ADVANCED_BREP_SHAPE_REPRESENTATION\s*\([^;]*?,\s*#(\d+)\s*\)\s*;/gi),
  ];
  if (reps.length !== 1 || /\bSTYLED_ITEM\s*\(/i.test(text)) return empty;
  const records = [...text.matchAll(/#(\d+)\s*=\s*(\w+)?/g)];
  let next = 1;
  const faces = new Set();
  for (const match of records) {
    next = Math.max(next, Number(match[1]) + 1);
    if (match[2]?.toUpperCase() === 'ADVANCED_FACE') faces.add(Number(match[1]));
  }
  const lines = [];
  const items = [];
  const groups = new Map();
  const entity = (type) => {
    const id = next++;
    lines.push('#' + id + '=' + type + ';');
    return '#' + id;
  };
  for (const [face, ids] of wanted) {
    if (!faces.has(face)) continue;
    const key = (0x2583ad + items.length * 977) & 0xffffff;
    const rgb = [key >> 16, (key >> 8) & 255, key & 255].map((v) => (v / 255).toFixed(8));
    const color = entity("COLOUR_RGB(''," + rgb.join(',') + ')');
    const paint = entity("FILL_AREA_STYLE_COLOUR(''," + color + ')');
    const fill = entity("FILL_AREA_STYLE('',(" + paint + '))');
    const surface = entity('SURFACE_STYLE_FILL_AREA(' + fill + ')');
    const side = entity("SURFACE_SIDE_STYLE('',(" + surface + '))');
    const usage = entity('SURFACE_STYLE_USAGE(.BOTH.,' + side + ')');
    const style = entity('PRESENTATION_STYLE_ASSIGNMENT((' + usage + '))');
    items.push(entity("STYLED_ITEM('',(" + style + '),#' + face + ')'));
    groups.set(key, ids);
  }
  if (!items.length) return empty;
  entity(
    "MECHANICAL_DESIGN_GEOMETRIC_PRESENTATION_REPRESENTATION('',(" +
      items.join(',') +
      '),#' +
      reps[0][1] +
      ')',
  );
  const end = /ENDSEC;\s*END-ISO-10303-21;\s*$/i;
  if (!end.test(text)) return empty;
  return {
    bytes: new TextEncoder().encode(text.replace(end, (match) => lines.join('\n') + '\n' + match)),
    groups,
  };
}

function colorKey(linear) {
  const rgb = linear.map((v) =>
    Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055)),
  );
  return (rgb[0] << 16) | (rgb[1] << 8) | rgb[2];
}

self.onmessage = async ({ data }) => {
  try {
    importScripts(data.library);
    const occt = await self.occtimportjs({ locateFile: () => data.wasm });
    const bytes = new Uint8Array(data.buffer);
    let tagged = { bytes, groups: new Map() };
    try {
      tagged = withFaceStyles(bytes, data.features);
    } catch {
      /* binary or non-UTF8 metadata */
    }
    const params = {
      linearUnit: 'millimeter',
      linearDeflectionType: 'bounding_box_ratio',
      linearDeflection: 0.001,
      angularDeflection: 0.35,
    };
    let model = occt.ReadStepFile(tagged.bytes, params);
    if (!model.success && tagged.groups.size) {
      model = occt.ReadStepFile(bytes, params);
      tagged.groups.clear();
    }
    if (!model.success || !model.meshes.length)
      throw new Error('Не удалось прочитать геометрию STEP.');
    const meshes = model.meshes.map((mesh) => {
      const positions = Float32Array.from(mesh.attributes.position.array);
      const indices = Uint32Array.from(mesh.index.array);
      const faces = mesh.brep_faces.map((face) => ({
        first: face.first,
        last: face.last,
        elements: face.color ? (tagged.groups.get(colorKey(face.color)) ?? []) : [],
      }));
      return { positions, indices, faces };
    });
    self.postMessage(
      { meshes },
      meshes.flatMap((m) => [m.positions.buffer, m.indices.buffer]),
    );
  } catch (error) {
    self.postMessage({ error: error.message || 'Ошибка чтения модели.' });
  }
};
