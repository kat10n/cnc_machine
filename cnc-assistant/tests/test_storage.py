"""Run against a temporary PostgreSQL schema with CNC_TEST_DATABASE_URL set."""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from cnc_team.intake import DatasetManifest, ProductionAssignment, ManifestFile, dataset_digest
from cnc_team.storage import register_run


@unittest.skipUnless(os.environ.get("CNC_TEST_DATABASE_URL"), "PostgreSQL integration DSN not set")
class RegistrationTest(unittest.TestCase):
    def test_idempotent_registration_checks_conflicts_and_parent(self):
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from cnc_team.contracts import RunContext

        dsn = os.environ["CNC_TEST_DATABASE_URL"]
        schema = "cnc_test_" + uuid4().hex
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            try:
                isolated_dsn = make_conninfo(dsn, options=f"-c search_path={schema}")
                migration = Path(__file__).resolve().parents[1] / "sql" / "001_initial.sql"
                with psycopg.connect(isolated_dsn, autocommit=True) as db:
                    db.execute(migration.read_text())
                files = {"A01": ManifestFile(path="test.step", sha256="b" * 64)}
                manifest = DatasetManifest(
                    part_id="NP-04", dataset_version=dataset_digest("NP-04", files), as_of=datetime.now(timezone.utc),
                    job=ProductionAssignment(drawing_name="Test", material="Test", stock_mm=(5, 5, 5),
                            finished_mm=(4, 4, 4), lot_size=1),
                    files=files)
                first = RunContext(run_id=uuid4(), parent_run_id=None, revision="1",
                                   part_id=manifest.part_id, dataset_version=manifest.dataset_version,
                                   as_of=manifest.as_of)
                with ThreadPoolExecutor(max_workers=2) as executor:
                    registrations = [executor.submit(register_run, isolated_dsn, manifest, first)
                                     for _ in range(2)]
                    for future in registrations:
                        future.result()
                with self.assertRaisesRegex(ValueError, "run_id"):
                    register_run(isolated_dsn, manifest, first.model_copy(update={"revision": "2"}))
                second = first.model_copy(update={"run_id": uuid4(), "parent_run_id": first.run_id})
                register_run(isolated_dsn, manifest, second)
                other_files = {"A01": ManifestFile(path="test.step", sha256="c" * 64)}
                other_version = dataset_digest(manifest.part_id, other_files)
                other = manifest.model_copy(update={"dataset_version": other_version, "files": other_files})
                orphan = first.model_copy(update={"run_id": uuid4(), "parent_run_id": uuid4(),
                                                  "dataset_version": other_version})
                with self.assertRaises(psycopg.errors.ForeignKeyViolation):
                    register_run(isolated_dsn, other, orphan)
                with psycopg.connect(isolated_dsn) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM dataset_versions").fetchone(), (1,))
                    self.assertEqual(db.execute("SELECT count(*) FROM runs").fetchone(), (2,))
                    self.assertEqual(db.execute("SELECT count(*) FROM dataset_files").fetchone(), (1,))
            finally:
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
