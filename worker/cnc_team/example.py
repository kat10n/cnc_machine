"""Учебные сообщения для разработки агентов. Здесь нет вызовов моделей, CAD или экспорта карт."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from . import contracts as c
from .intake import DatasetManifest, dataset_digest
from .pipeline import Agents, run_pipeline
from .runtime import initial_requests


def _source(file_id: str, locator: str) -> c.SourceRef:
    return c.SourceRef(file_id=file_id, locator=locator)


def _rules(request: c.RulesInput) -> c.RulesOutput:
    rule = c.Rule(
        rule_id="U03",
        quote=("Сначала проверяйте доступность станка и технологическую возможность операции, "
               "затем сравнивайте риск отказа среди применимых вариантов."),
        applies_to="выбор станка",
        source=_source("A04", "U03"),
    )
    return c.RulesOutput(context=request.context, rules=[rule], extractor_version="fixture-handwritten")


def _geometry(request: c.GeometryInput) -> c.GeometryOutput:
    hole = c.Feature(
        feature_id="H04", kind="hole", side="top", center_mm=(93, 58, 15), axis=(0, 0, 1),
        diameter_mm=10, through=True, source=_source("A01", "учебная грань H04"),
    )
    diameter = c.Requirement(
        requirement_id="RQ-25", feature_id="H04", parameter="диаметр",
        nominal=10, lower=10, upper=10.015, unit="mm", instrument_id="INS-04",
        source=_source("A02", "RQ-25"),
    )
    return c.GeometryOutput(
        context=request.context, bounds_mm=(110, 70, 15), features=[hole],
        requirements=[diameter],
    )


def _forecast(request: c.ForecastInput) -> c.ForecastOutput:
    # Фиксированные числа для тестирования стыка, без обучения и оценки качества.
    probabilities = {"M01": 0.08, "M02": 0.25, "M03": 0.41}
    return c.ForecastOutput(
        context=request.context, model_version="synthetic-fixture",
        data_notes=["Вероятности заданы вручную для проверки передачи данных."],
        risks=[c.MachineRisk(machine_id=k, probability=v) for k, v in probabilities.items()],
    )


def _operations(include_drilling: bool) -> list[c.Operation]:
    """Фрагмент маршрута после подготовки баз. Номера не меняются при исправлении."""
    def operation(number, code, station, setup, reason, dependencies=()):
        return c.Operation(
            number=number, operation_code=code, workstation_id=station, feature_ids=["H04"],
            setup=setup, rationale=reason, depends_on=dependencies,
            sources=[_source("A05_02", code)],
        )

    steps = []
    if include_drilling:
        steps.append(operation("010", "OP50", "M01", "FX02, доступ сверху",
                               "Сверление Ø9,8 перед развёртыванием."))
    steps.extend([
        operation("020", "OP60", "M01", "FX02, доступ сверху",
                  "Чистовое развёртывание. M01 применим и имеет меньший учебный риск.",
                  ["010"] if include_drilling else []),
        operation("030", "OP15", "LOG01", "FX03, лоток",
                  "Передача на рабочее место контроля.", ["020"]),
        operation("040", "OP80", "Q01", "FX04, контроль",
                  "Проверка размера H04 по RQ-25.", ["030"]),
    ])
    return steps


def _route(request: c.RouteInput) -> c.RouteOutput:
    repaired = any(issue.code == "MISSING_PREDRILL" for issue in request.feedback)
    return c.RouteOutput(context=request.context, operations=_operations(repaired))


def _review(request: c.ReviewInput) -> c.ReviewOutput:
    steps = request.route.operations
    reaming_index = next(i for i, step in enumerate(steps) if step.operation_code == "OP60")
    reaming = steps[reaming_index]
    prepared = any(
        step.operation_code == "OP50" and step.feature_ids == reaming.feature_ids
        for step in steps[:reaming_index]
    )
    if not prepared:
        issue = c.Issue(
            operation_number=reaming.number, code="MISSING_PREDRILL",
            message="OP60 требует отверстие Ø9,8. Добавьте подготовительное сверление OP50.",
            source=_source("A05_02", "OP60"),
        )
        return c.ReviewOutput(context=request.context, status="revise", issues=[issue])

    transitions = [
        c.Transition(
            operation_number="010", transition_code="P50A", description="Просверлить Ø9,8.",
            setup="Доступ сверху", tool_id="T04", fixture_id="FX02", mode_id="RES_D98",
            spindle_rpm=2000, feed_mm_min=150,
            sources=[_source("A05_03", "P50A"), _source("A06_02", "RES_D98")],
        ),
        c.Transition(
            operation_number="020", transition_code="P60A", description="Развернуть Ø10.",
            setup="Доступ сверху", tool_id="T05", fixture_id="FX02", mode_id="RES_REAM",
            spindle_rpm=1200, feed_mm_min=120,
            holder_id="AH01", sources=[_source("A05_03", "P60A"), _source("A06_02", "RES_REAM")],
        ),
        c.Transition(
            operation_number="030", transition_code="P15A", description="Передать в лотке.",
            setup="Передача между рабочими местами", fixture_id="FX03",
            sources=[_source("A05_03", "P15A")],
        ),
    ]
    check = c.Inspection(
        operation_number="040", requirement_id="RQ-25", instrument_id="INS-04",
        method="Измерить диаметр нутромером.", lower=10, upper=10.015, unit="mm",
        sources=[_source("A02", "RQ-25"), _source("A06_01", "INS-04")],
    )
    return c.ReviewOutput(context=request.context, status="approved",
                          transitions=transitions, checks=[check])


def _export(request: c.ExportInput) -> c.ExportOutput:
    # Пример ссылок на результаты агента 5; сами технологические карты не создаются.
    docs = [
        c.DocumentRef(kind="route_card", artifact_id="demo-MK",
                      operation_numbers=[op.number for op in request.route.operations]),
        c.DocumentRef(kind="operation_card", artifact_id="demo-OK-010", operation_numbers=["010"]),
        c.DocumentRef(kind="operation_card", artifact_id="demo-OK-020", operation_numbers=["020"]),
        c.DocumentRef(kind="inspection_card", artifact_id="demo-TK", operation_numbers=["040"]),
        c.DocumentRef(kind="input_summary", artifact_id="demo-in"),
        c.DocumentRef(kind="risk_summary", artifact_id="demo-risk"),
        c.DocumentRef(kind="questions", artifact_id="demo-questions"),
    ]
    return c.ExportOutput(context=request.context, documents=docs)


def run_example(
    out: Path, *, manifest: DatasetManifest | None = None,
    parent_context: c.RunContext | None = None,
) -> c.ExportOutput:
    """Записать полный обмен как JSON в новую или пустую папку и вернуть ответ агента 5."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise FileExistsError(f"Для примера нужна новая или пустая папка: {out}")

    if (parent_context is None) != (manifest is None):
        raise ValueError("Для связанного примера нужны и контекст запуска, и манифест.")
    if manifest is not None and parent_context is not None:
        if parent_context.part_id != "NP-04" or parent_context.purpose == "fixture":
            raise ValueError("Для учебного примера H04 нужен исходный запуск детали NP-04.")
        if dataset_digest(manifest.part_id, manifest.files) != manifest.dataset_version:
            raise ValueError("Контрольная сумма манифеста не совпадает с его содержимым.")
        context = c.RunContext.model_validate({
            **parent_context.model_dump(), "run_id": uuid4(), "purpose": "fixture",
            "parent_run_id": parent_context.run_id,
        })
        rules_input, geometry_input, forecast_input = initial_requests(context, manifest)
    else:
        context = c.RunContext(
            run_id=uuid4(), part_id="DEMO-NP", revision="fixture-v1", purpose="fixture",
            as_of=datetime.fromisoformat("2026-11-28T09:00:00+03:00"),
            dataset_version=sha256(b"cnc-team-contract-example:synthetic-h04-v1").hexdigest(),
        )
        job = c.Job(material="EN AW-6082 T6", stock_mm=(114, 74, 19),
                    lot_size=24, source=_source("A03", "учебный заказ"))
        rules_input = c.RulesInput(context=context, job=job, rules_file="A04", forms_file="A07_01")
        geometry_input = c.GeometryInput(context=context, step_file="A01", requirements_file="A02")
        forecast_input = c.ForecastInput(context=context, history_file="A08", events_file="A09")
    messages = {}
    numbers = {"rules": 1, "geometry": 2, "forecast": 6, "route": 3, "review": 4, "export": 5}

    def observe(stage, attempt, request, response):
        iteration = f"-attempt-{attempt:02d}" if stage in ("route", "review") else ""
        prefix = f"{numbers[stage]:02d}-{stage}{iteration}"
        messages[f"{prefix}-in.json"] = request.model_dump_json(indent=2)
        messages[f"{prefix}-out.json"] = response.model_dump_json(indent=2)

    result = run_pipeline(
        Agents(rules=_rules, geometry=_geometry, forecast=_forecast, route=_route,
               review=_review, export=_export),
        rules_input, geometry_input, forecast_input, observe=observe,
        requirement_scope="fixture_fragment",
    )
    if result.status != "completed" or result.export is None:
        raise RuntimeError(f"Учебный сценарий завершился раньше выпуска: {result.reason}")

    with TemporaryDirectory(prefix=".cnc-example-", dir=out.parent) as temp:
        bundle = Path(temp) / "exchange"
        bundle.mkdir()
        for name, content in messages.items():
            (bundle / name).write_text(content + "\n", encoding="utf-8")
        if manifest is not None:
            for name, metadata in [("manifest", manifest), ("context", context)]:
                (bundle / f"{name}.json").write_text(metadata.model_dump_json(indent=2) + "\n",
                                                     encoding="utf-8")
        (bundle / "README.txt").write_text(
            "Учебный обмен сообщениями. Значения выходов агентов фиксированы, риски и результаты учебные.\n"
            "Каждый *-in.json можно передать своему агенту отдельно; *-out.json показывает тип ответа.\n"
            "Файлы 03/04 содержат оба обращения. Пример охватывает только диаметр H04.\n"
            "Для чтения исходников своей ролью используйте зарегистрированный комплект и его манифест.\n"
            "Выпуск карт, CAD и ML здесь не выполняются.\n",
            encoding="utf-8",
        )
        if out.exists():
            out.rmdir()
        bundle.rename(out)
    return result.export
