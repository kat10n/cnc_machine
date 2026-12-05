"""Write reproducible OPC archives, independent of the worker clock."""
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def save_docx(doc, path):
    original = BytesIO()
    doc.save(original)
    with ZipFile(original) as source, ZipFile(path, "w") as output:
        for name in sorted(source.namelist()):
            entry = ZipInfo(name)  # Fixed 1980-01-01 ZIP timestamp.
            entry.create_system = 3
            output.writestr(entry, source.read(name), compress_type=ZIP_DEFLATED)
