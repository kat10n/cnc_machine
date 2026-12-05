"""Channel statistics for the DiSco DAT variant in the AXILE/MAHO data set."""
import csv
from pathlib import PurePosixPath
from struct import Struct

from ..contracts import DocumentRef
from ..runtime import RunFiles


_BLOCK = Struct("<BI")
_COUNT = Struct("<I")
_HEADER_SIZE = 15227
_CHANNEL_IDS = {0xA1: "A", 0xA2: "B"}


def channels(data: bytes):
    import numpy as np

    # DiSco stores the block length including tag and length. A0 contains the
    # recorder settings, 01 the capture settings, A1/A2 little-endian volts.
    if (len(data) < _HEADER_SIZE + 9 + 5 or _BLOCK.unpack_from(data) != (0xA0, _HEADER_SIZE)
            or _BLOCK.unpack_from(data, _HEADER_SIZE) != (1, 9)):
        raise ValueError("Неизвестный формат DAT. Ожидается осциллограмма DiSco AXILE/MAHO.")
    pos = _HEADER_SIZE + 9
    seen = set()
    while pos + _BLOCK.size <= len(data):
        tag, size = _BLOCK.unpack_from(data, pos)
        if tag == size == 0 and seen and pos + _BLOCK.size == len(data):
            return
        if tag not in _CHANNEL_IDS or tag in seen or size < 17 or pos + size > len(data):
            break
        count, = _COUNT.unpack_from(data, pos + _BLOCK.size)
        if size != 9 + 8 * count:
            break
        signal = np.frombuffer(data, dtype="<f8", count=count, offset=pos + 9)
        if not np.isfinite(signal).all():
            raise ValueError("Канал содержит неконечные отсчёты.")
        yield _CHANNEL_IDS[tag], signal
        seen.add(tag)
        pos += size
    raise ValueError("Повреждены блоки каналов или конец осциллограммы DiSco.")


def statistics(signal):
    import numpy as np

    # Normalize before computing moments to avoid overflow on malformed input.
    low, high = float(signal.min()), float(signal.max())
    if low == high:
        return low, high, low, 0.0, None, None
    scale = max(abs(low), abs(high))
    centered = signal / scale
    mean = float(centered.mean())
    centered -= mean
    mean_square = float(np.mean(centered ** 2))
    rms = mean_square ** 0.5
    crest = max(abs(float(centered.min())), abs(float(centered.max()))) / rms
    excess = float(np.mean(centered ** 4)) / mean_square ** 2 - 3
    return low, high, mean * scale, rms * scale, crest, excess


def write_vibration(files: RunFiles) -> list[DocumentRef]:
    sources = sorted((item.path, key) for key, item in files.manifest.files.items() if key.startswith("DAT_"))
    if not sources:
        return []
    name = "vibration.csv"
    with (files.output_dir / name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("Файл", "SHA-256", "Канал", "Отсчёты", "Минимум (В)", "Максимум (В)",
                         "Среднее (В)", "СКЗ без постоянной составляющей (В)", "Пик-фактор", "Эксцесс"))
        for path, key in sources:
            try:
                for channel, signal in channels(files.read(key)):
                    writer.writerow(("./" + path, files.manifest.files[key].sha256, channel, len(signal),
                                     *(format(v, ".10g") if v is not None else "" for v in statistics(signal))))
            except ValueError as exc:
                raise ValueError(f"{PurePosixPath(path).name}: {exc}") from exc
    return [DocumentRef(kind="vibration_summary", artifact_id=name)]
