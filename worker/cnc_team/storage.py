"""Атомарная регистрация входов и запуска. Миграцию применяют один раз до запуска."""
from typing import TYPE_CHECKING

from .intake import DatasetManifest, dataset_digest

if TYPE_CHECKING:
    from .contracts import RunContext


def register_run(dsn: str, manifest: DatasetManifest, context: "RunContext") -> None:
    """Повтор с теми же данными идемпотентен. Изменение существующей версии — ошибка."""
    if context.purpose != "case":
        raise ValueError("Учебные сообщения с purpose=fixture не регистрируются как производственный запуск.")
    if (context.part_id, context.dataset_version, context.as_of) != (
        manifest.part_id, manifest.dataset_version, manifest.as_of
    ):
        raise ValueError("Контекст запуска не соответствует версии комплекта, детали или времени.")
    if dataset_digest(manifest.part_id, manifest.files) != manifest.dataset_version:
        raise ValueError("Контрольная сумма реестра файлов не совпадает с версией комплекта.")
    if context.parent_run_id == context.run_id:
        raise ValueError("Запуск не может быть родителем самого себя.")
    try:
        import psycopg
        from psycopg.types.json import Jsonb
    except ImportError as exc:
        raise RuntimeError("Для PostgreSQL установите проект с дополнительной группой [postgres].") from exc

    job_json = manifest.job.model_dump(mode="json")
    with psycopg.connect(dsn) as connection, connection.cursor() as cur:
        cur.execute(
            """INSERT INTO dataset_versions (dataset_version, part_id, job)
               VALUES (%s, %s, %s) ON CONFLICT DO NOTHING
               RETURNING dataset_version""",
            (manifest.dataset_version, manifest.part_id, Jsonb(job_json)),
        )
        if cur.fetchone():
            cur.executemany(
                """INSERT INTO dataset_files (dataset_version, file_id, relative_path, sha256)
                   VALUES (%s, %s, %s, %s)""",
                [(manifest.dataset_version, key, item.path, item.sha256)
                 for key, item in manifest.files.items()],
            )
        else:
            cur.execute(
                "SELECT part_id, job FROM dataset_versions WHERE dataset_version=%s",
                (manifest.dataset_version,),
            )
            if cur.fetchone() != (manifest.part_id, job_json):
                raise ValueError("Сохранённое задание для этой версии комплекта отличается.")
            cur.execute(
                "SELECT file_id, sha256 FROM dataset_files WHERE dataset_version=%s",
                (manifest.dataset_version,),
            )
            if dict(cur.fetchall()) != {key: item.sha256 for key, item in manifest.files.items()}:
                raise ValueError("Сохранённый состав файлов версии комплекта отличается.")
        values = (context.part_id, context.revision, context.dataset_version,
                  context.as_of, context.parent_run_id)
        cur.execute(
            """INSERT INTO runs (run_id, part_id, revision, dataset_version, as_of, parent_run_id)
               VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING
               RETURNING run_id""",
            (context.run_id, *values),
        )
        if cur.fetchone() is None:
            cur.execute(
                """SELECT part_id, revision, dataset_version, as_of, parent_run_id
                   FROM runs WHERE run_id=%s""", (context.run_id,),
            )
            if cur.fetchone() != values:
                raise ValueError("Этот run_id уже зарегистрирован с другими параметрами.")
