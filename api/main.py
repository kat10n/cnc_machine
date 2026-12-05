"""HTTP-контракт над очередью, снимками и результатами расчёта."""
from contextlib import asynccontextmanager
from io import BytesIO
import json
import mimetypes
import os
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID
from zipfile import ZipFile, ZipInfo

from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi_offline import FastAPIOffline
from pydantic import BaseModel, Field
from cnc_team import agents, contracts as c
from cnc_team.agents import document_questions, _question_models
from cnc_team.bundles import MAX_CHANGE, MAX_UPLOAD, read_availability
from cnc_team.intake import DatasetManifest, read_verified
from cnc_team.runtime import RunFiles, initial_requests
from cnc_team.run_store import Mode, RunConflict, RunRecord, RunStore

from .views import Comparison, OperationView, changes_between, operation_views, read_package


class RunResult(BaseModel):
    run: RunRecord
    context: c.RunContext | None = None
    job: c.Job | None = None
    rules: c.RulesOutput | None = None
    forecast: c.ForecastOutput | None = None
    operations: list[OperationView] = []
    documents: tuple[c.DocumentRef, ...] = ()
    sketch_issues: tuple[c.Issue, ...] = ()
    issues: list[c.Issue] = []
    attempts: int = 0


class RuleQuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    method: Literal["search"] = "search"


class DocumentQuestionRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    scope: Literal["all", "A04", "A07"] = "all"


def _fail(status: int, code: str, message: str):
    raise HTTPException(status, detail={"code": code, "message": message})


def _job(store: RunStore, run_id: UUID) -> RunRecord:
    job = store.get(run_id)
    if job is None:
        _fail(404, "RUN_NOT_FOUND", "Запуск не найден.")
    return job


def _result_dir(store: RunStore, job: RunRecord) -> Path:
    if job.status in {"queued", "running"}:
        _fail(409, "RESULT_NOT_READY", "Расчёт ещё выполняется.")
    return store.directory(job.run_id) / "result"


def _upload(file: UploadFile, limit: int) -> bytes:
    try:
        data = file.file.read(limit + 1)
        if not data:
            _fail(422, "EMPTY_FILE", "Файл пуст.")
        if len(data) > limit:
            _fail(413, "FILE_TOO_LARGE", "Размер файла превышает допустимый.")
        return data
    finally:
        file.file.close()


def _response(response: Response, run: RunRecord) -> RunRecord:
    response.headers["Location"] = f"/api/v1/runs/{run.run_id}"
    return run


def _mount_web(app: FastAPI) -> None:
    """Раздаёт собранный интерфейс на / и /assets, если сборка присутствует.

    Без catch-all: экран восстанавливается по query-параметрам, поэтому API,
    /health, /openapi.json и /docs остаются нетронутыми, а поставка без сборки
    (например, при запуске только бэкенда) продолжает работать как раньше.
    """
    web_dir = Path(os.environ.get("CNC_WEB_DIR", Path(__file__).parent / "static"))
    index = web_dir / "index.html"
    if not index.is_file():
        return

    app.mount("/workplace-assets", StaticFiles(directory=web_dir), name="workplace-assets")
    assets = web_dir / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/", include_in_schema=False)
    def index_page() -> FileResponse:
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    @app.get("/favicon.svg", include_in_schema=False)
    def favicon() -> FileResponse:
        icon = web_dir / "favicon.svg"
        if not icon.is_file():
            raise HTTPException(404)
        return FileResponse(icon)


def create_app(root: Path | None = None, *, allow_fixtures: bool | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.store = RunStore(root or Path(os.environ.get("CNC_DATA_DIR", "runs/service")))
        app.state.allow_fixtures = (allow_fixtures if allow_fixtures is not None
                                    else os.environ.get("CNC_ALLOW_FIXTURES") == "1")
        yield

    app = FastAPIOffline(title="CNC Assistant", version="1", lifespan=lifespan,
                         swagger_ui_parameters={"validatorUrl": None},
                         telemetry={"tracing": False, "metrics": False, "logs": False})
    prefix = "/api/v1/runs"

    @app.get("/health")
    def health(request: Request):
        with request.app.state.store.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status": "ok"}

    @app.get(prefix, response_model=list[RunRecord])
    def list_runs(request: Request, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                  offset: Annotated[int, Query(ge=0)] = 0):
        return request.app.state.store.list(limit, offset)

    @app.post(prefix, status_code=202, response_model=RunRecord)
    def submit(request: Request, response: Response, bundle: Annotated[UploadFile, File()],
               part_id: Annotated[str, Form(pattern=r"^[\w-]+$", min_length=1, max_length=50)],
               revision: Annotated[str, Form(min_length=1, max_length=100)],
               mode: Annotated[Mode, Form()] = "live",
               include_sketches: Annotated[bool, Form()] = False,
               idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None):
        if mode == "fixture" and not request.app.state.allow_fixtures:
            _fail(422, "FIXTURES_DISABLED", "Учебный режим отключён в конфигурации сервера.")
        if not revision.strip():
            _fail(422, "INVALID_REVISION", "Укажите версию детали.")
        payload = _upload(bundle, MAX_UPLOAD)
        if not payload.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            _fail(422, "INVALID_ARCHIVE", "Ожидается ZIP с комплектом участника.")
        try:
            run = request.app.state.store.enqueue(part_id=part_id, revision=revision.strip(),
                                                 mode=mode, payload=payload, key=idempotency_key,
                                                 include_sketches=include_sketches)
        except RunConflict as exc:
            _fail(409, "IDEMPOTENCY_CONFLICT", str(exc))
        return _response(response, run)

    @app.get(prefix + "/{run_id}", response_model=RunRecord)
    def status(run_id: UUID, request: Request):
        return _job(request.app.state.store, run_id)

    @app.get(prefix + "/{run_id}/result", response_model=RunResult)
    def result(run_id: UUID, request: Request):
        store = request.app.state.store
        job = _job(store, run_id)
        folder = _result_dir(store, job)
        if job.status == "failed":
            return RunResult(run=job)
        summary = json.loads((folder / "result.json").read_bytes())
        ctx = c.RunContext.model_validate_json((folder / "context.json").read_bytes())
        manifest = DatasetManifest.model_validate_json((folder / "manifest.json").read_bytes())
        rules_path = folder / "trace" / "rules-01-out.json"
        rules = c.RulesOutput.model_validate_json(rules_path.read_bytes()) if rules_path.is_file() else None
        if job.status != "completed":
            return RunResult(run=job, context=ctx, job=manifest.job, rules=rules, issues=summary["issues"],
                             attempts=summary["attempts"])
        packet, index = read_package(folder)
        return RunResult(run=job, context=ctx, job=packet.job, rules=packet.rules, forecast=packet.forecast,
                         attempts=summary["attempts"], operations=operation_views(packet, index),
                         documents=index.documents, sketch_issues=index.sketch_issues)

    @app.post(prefix + "/{run_id}/rule-questions", response_model=c.RulesOutput)
    def ask_rule_question(run_id: UUID, payload: RuleQuestionRequest, request: Request):
        store = request.app.state.store
        job = _job(store, run_id)
        folder = _result_dir(store, job)
        if job.status == "failed":
            _fail(409, "RUN_FAILED", "У запуска нет проверенного снимка правил.")
        question = payload.question.strip()
        if not question:
            _fail(422, "EMPTY_QUESTION", "Введите вопрос технолога.")
        context = c.RunContext.model_validate_json((folder / "context.json").read_bytes())
        manifest = DatasetManifest.model_validate_json((folder / "manifest.json").read_bytes())
        rules_input, _, _ = initial_requests(context, manifest)
        rules_input = rules_input.model_copy(update={"technologist_question": question,
                                             "question_method": payload.method})
        files = RunFiles(store.input_root(job), manifest, folder)
        return agents.bind(files).rules(rules_input)

    def ask_document_question(run_id: UUID, payload: DocumentQuestionRequest, request: Request):
        store = request.app.state.store
        job = _job(store, run_id)
        folder = _result_dir(store, job)
        if job.status == "failed":
            _fail(409, "RUN_FAILED", "Снимок документов недоступен.")
        question = payload.question.strip()
        if not question:
            _fail(422, "EMPTY_QUESTION", "Введите вопрос технолога.")
        manifest = DatasetManifest.model_validate_json((folder / "manifest.json").read_bytes())
        files = RunFiles(store.input_root(job), manifest, folder)
        items = []
        for key in ("A04", "A07_01", "A07_02"):
            if key in manifest.files and (payload.scope == "all" or key.startswith(payload.scope)):
                try:
                    raw = files.read(key)
                except (ValueError, OSError):
                    _fail(409, "SOURCE_CHANGED", "Нарушена целостность исходного файла.")
                items.extend(document_questions.passages(key, raw))
        if not items:
            _fail(409, "SOURCE_NOT_FOUND", "Выбранные документы отсутствуют в снимке.")
        try:
            result = document_questions.answer(question, items)
        except _question_models.SelectionError as exc:
            _fail(503, "MODEL_ERROR", str(exc))
        return {**result, "note": document_questions.NO_ANSWER if not result["evidence"] else None}

    if os.environ.get("CNC_LOCAL_MODEL"):
        app.post(prefix + "/{run_id}/document-questions")(ask_document_question)

    @app.post(prefix + "/{run_id}/recalculations", status_code=202, response_model=RunRecord)
    def recalculate(run_id: UUID, request: Request, response: Response, change: Annotated[UploadFile, File()],
                    idempotency_key: Annotated[str | None, Header(min_length=1, max_length=128)] = None):
        store = request.app.state.store
        job = _job(store, run_id)
        if job.status not in {"completed", "blocked", "needs_engineer"}:
            _fail(409, "PARENT_NOT_READY", "Для пересчёта нужен сохранённый результат.")
        payload = _upload(change, MAX_CHANGE)
        try:
            read_availability(payload)
        except ValueError as exc:
            _fail(422, "INVALID_CHANGE", str(exc))
        try:
            child = store.enqueue(part_id=job.part_id, revision=job.revision, mode=job.mode,
                                  parent=job, payload=payload, key=idempotency_key)
        except RunConflict as exc:
            _fail(409, "IDEMPOTENCY_CONFLICT", str(exc))
        return _response(response, child)

    @app.get(prefix + "/{run_id}/comparison", response_model=Comparison)
    def comparison(run_id: UUID, request: Request):
        store = request.app.state.store
        job = _job(store, run_id)
        if job.parent_run_id is None:
            _fail(409, "NO_PARENT", "У запуска нет родительской версии.")
        parent = _job(store, job.parent_run_id)
        out = _result_dir(store, job)
        if job.status == "failed":
            _fail(409, "COMPARISON_UNAVAILABLE", "Дочерний расчёт завершился технической ошибкой.")
        summary = json.loads((out / "result.json").read_bytes())
        changes = []
        if job.status == parent.status == "completed":
            changes = changes_between(operation_views(*read_package(_result_dir(store, parent))),
                                      operation_views(*read_package(out)))
        return Comparison(before_run_id=parent.run_id, after_run_id=job.run_id, changes=changes,
                          before_status=parent.status, after_status=job.status, issues=summary["issues"],
                          availability_changes=read_availability((out.parent / "change.csv").read_bytes()))

    def published_documents(run_id: UUID, request: Request):
        store = request.app.state.store
        job = _job(store, run_id)
        folder = _result_dir(store, job)
        if job.status != "completed":
            _fail(404, "ARTIFACT_NOT_FOUND", "У запуска нет опубликованного комплекта карт.")
        _, index = read_package(folder)
        return job, folder, [doc.artifact_id for doc in index.documents]

    def document_path(folder: Path, name: str) -> Path:
        file = (folder / name).resolve()
        if file.parent != folder.resolve() or file.name != name or "\\" in name or not file.is_file():
            _fail(404, "ARTIFACT_NOT_FOUND", "Файл опубликованного документа недоступен.")
        return file

    @app.get(prefix + "/{run_id}/documents.zip", response_class=Response,
             responses={200: {"content": {"application/zip": {}}}})
    def documents_archive(run_id: UUID, request: Request):
        job, folder, names = published_documents(run_id, request)
        if not names:
            _fail(404, "ARTIFACT_NOT_FOUND", "У запуска нет опубликованных документов.")
        output = BytesIO()
        with ZipFile(output, "w") as archive:
            for name in sorted(names):
                # A fixed ZIP timestamp keeps repeated downloads byte-identical.
                archive.writestr(ZipInfo(name), document_path(folder, name).read_bytes())
        filename = quote(f"{job.part_id}-{run_id}.zip", safe="")
        return Response(output.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})

    @app.get(prefix + "/{run_id}/artifacts/{artifact_id}", response_class=FileResponse)
    def artifact(run_id: UUID, artifact_id: str, request: Request):
        _, folder, names = published_documents(run_id, request)
        if artifact_id not in names:
            _fail(404, "ARTIFACT_NOT_FOUND", "Документ не найден в описи запуска.")
        file = document_path(folder, artifact_id)
        return FileResponse(file, filename=file.name)

    @app.get(prefix + "/{run_id}/sources/{file_id}")
    def source(run_id: UUID, file_id: str, request: Request):
        store = request.app.state.store
        job = _job(store, run_id)
        folder = _result_dir(store, job)
        if job.status == "failed":
            _fail(404, "SOURCE_NOT_FOUND", "Снимок источников не опубликован.")
        if file_id == "forecast-01-out":
            path = folder / "trace" / "forecast-01-out.json"
            if path.is_file():
                return FileResponse(path, filename=path.name)
        if file_id == "A10_03" and job.parent_run_id is not None:
            path = folder.parent / "change.csv"
            return FileResponse(path, filename="A10_03.csv")
        if file_id.startswith("A10_03@"):
            ref = file_id.partition("@")[2]
            cursor = job
            while cursor.parent_run_id is not None:
                if str(cursor.run_id) == ref:
                    path = store.directory(cursor.run_id) / "change.csv"
                    return FileResponse(path, filename="A10_03.csv")
                cursor = _job(store, cursor.parent_run_id)
        manifest = DatasetManifest.model_validate_json((folder / "manifest.json").read_bytes())
        if file_id not in manifest.files:
            _fail(404, "SOURCE_NOT_FOUND", "Источник не найден в манифесте запуска.")
        name = Path(manifest.files[file_id].path).name
        try:
            data = read_verified(store.input_root(job), manifest, file_id)
        except (ValueError, OSError):
            _fail(409, "SOURCE_CHANGED", "Нарушена целостность исходного файла.")
        return Response(data, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})

    _mount_web(app)

    return app


app = create_app()
