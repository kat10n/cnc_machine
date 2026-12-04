"""Исполнение очереди отдельным процессом."""
from dataclasses import replace
import json
import logging
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from zipfile import BadZipFile

from filelock import FileLock

from . import agents, contracts as c
from .bundles import read_availability, unpack_bundle
from .catalogs import read_table
from .intake import DatasetManifest, build_manifest
from .pipeline import run_pipeline
from .runtime import RunFiles, initial_requests
from .run_store import RunRecord, RunStore


log = logging.getLogger(__name__)


def _write(path, model):
    path.write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")


def _inputs(store: RunStore, job: RunRecord):
    folder = store.directory(job.run_id)
    if job.parent_run_id is None:
        root = unpack_bundle(folder / "bundle.zip", folder / "inputs")
        manifest = build_manifest(root, part_id=job.part_id)
        return root, manifest, {}

    saved = store.directory(job.parent_run_id) / "result"
    manifest = DatasetManifest.model_validate_json((saved / "manifest.json").read_bytes())
    root = store.input_root(job)
    change = read_availability((folder / "change.csv").read_bytes())
    return root, manifest, change


def _fixture_roles(roles, context, example: Path):
    manifest = DatasetManifest.model_validate_json((example / "manifest.json").read_bytes())
    if (context.part_id, context.dataset_version, context.as_of) != (
            manifest.part_id, manifest.dataset_version, manifest.as_of):
        raise ValueError("Учебные правила и прогноз подходят только к исходному комплекту NP-04.")
    payload = c.RouteInput.model_validate_json((example / "03-route-in.json").read_bytes())
    return replace(roles, rules=lambda request: payload.rules.model_copy(update={"context": request.context}),
                   forecast=lambda request: payload.forecast.model_copy(update={"context": request.context}))


def _run(store: RunStore, job: RunRecord, fixture: Path) -> None:
    root, manifest, change = _inputs(store, job)
    folder = store.directory(job.run_id)
    if job.parent_run_id is None:
        (folder / "input-root.txt").write_text(root.relative_to(folder).as_posix(), encoding="utf-8")
    context = c.RunContext(run_id=job.run_id, parent_run_id=job.parent_run_id, part_id=job.part_id,
                           revision=job.revision, as_of=manifest.as_of, dataset_version=manifest.dataset_version,
                           purpose="fixture" if job.mode == "fixture" else "case")
    with TemporaryDirectory(prefix=".staging-", dir=folder) as temp:
        out = Path(temp) / "result"
        trace = out / "trace"
        trace.mkdir(parents=True)
        files = RunFiles(root, manifest, out)
        roles = agents.bind(files)
        if job.mode == "fixture":
            roles = _fixture_roles(roles, context, fixture)
        overrides = {}
        if job.parent_run_id:
            parent = store.directory(job.parent_run_id) / "result" / "shop-state.json"
            overrides = json.loads(parent.read_bytes())
        if change:
            machines = read_table(files, "A05_01", "machine_id", "available")
            if unknown := change.keys() - machines.keys():
                raise ValueError("Неизвестные рабочие места: " + ", ".join(sorted(unknown)))
            for station, available in change.items():
                if available:
                    overrides.pop(station, None)
                else:
                    overrides[station] = str(job.run_id)

        def observe(stage, attempt, request, response):
            _write(trace / f"{stage}-{attempt:02d}-in.json", request)
            _write(trace / f"{stage}-{attempt:02d}-out.json", response)

        result = run_pipeline(roles, *initial_requests(context, manifest),
                              unavailable_machine_ids=tuple(sorted(overrides)),
                              unavailability_sources={
                                  station: c.SourceRef(file_id=f"A10_03@{origin}", locator=station)
                                  for station, origin in overrides.items()
                              },
                              observe=observe)
        _write(out / "manifest.json", manifest)
        _write(out / "context.json", context)
        summary = {"status": result.status, "attempts": result.attempts, "reason": result.reason,
                   "issues": [item.model_dump(mode="json") for item in result.issues]}
        (out / "result.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        (out / "shop-state.json").write_text(json.dumps(overrides), encoding="utf-8")
        if result.export:
            for doc in result.export.documents:
                path = (out / doc.artifact_id).resolve()
                if path.parent != out.resolve() or not path.is_file():
                    raise ValueError("Агент 5 вернул ссылку на отсутствующий документ.")
            _write(out / "response.json", result.export)
        out.rename(folder / "result")
    store.finish(job.run_id, result.status, result.reason)


def process_next(store: RunStore, fixture: Path) -> bool:
    job = store.claim()
    if job is None:
        return False
    try:
        _run(store, job, fixture)
    except NotImplementedError as exc:
        store.finish(job.run_id, "failed", str(exc), "AGENT_NOT_CONFIGURED")
    except (ValueError, BadZipFile) as exc:
        store.finish(job.run_id, "failed", str(exc), "INVALID_DATA")
    except Exception:
        log.exception("Ошибка исполнения %s", job.run_id)
        store.finish(job.run_id, "failed", "Не удалось выполнить расчёт. Проверьте журнал воркера.",
                     "PIPELINE_ERROR")
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    store = RunStore(Path(os.environ.get("CNC_DATA_DIR", "runs/service")))
    fixture = Path(os.environ.get("CNC_FIXTURE_DIR", "worker/examples/np04-route"))
    with FileLock(str(store.root / "worker.lock"), timeout=0):
        store.recover_interrupted()
        log.info("Воркер запущен, каталог данных %s", store.root)
        while True:
            if not process_next(store, fixture):
                time.sleep(0.5)


if __name__ == "__main__":
    main()
