"""Команды разработчика: реальные входы, учебный обмен, схема и проверка JSON."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from . import contracts as c
from . import agents
from .example import run_example
from .intake import DatasetManifest, build_manifest, dataset_digest
from .pipeline import make_export_input, run_pipeline, run_route_pipeline, validate_response
from .runtime import RunFiles, initial_requests


INTERFACES = {
    "rules": (c.RulesInput, c.RulesOutput),
    "geometry": (c.GeometryInput, c.GeometryOutput),
    "forecast": (c.ForecastInput, c.ForecastOutput),
    "route": (c.RouteInput, c.RouteOutput),
    "review": (c.ReviewInput, c.ReviewOutput),
    "export": (c.ExportInput, c.ExportOutput),
}


@contextmanager
def new_directory(target: Path):
    """Публикует либо весь набор JSON, либо ничего. Занятую папку не перезаписывает."""
    if target.exists():
        raise FileExistsError(f"Выберите новое имя выходной папки: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".cnc-", dir=target.parent) as temp:
        staging = Path(temp) / "output"
        staging.mkdir()
        yield staging
        staging.rename(target)


def init_run(args):
    manifest = build_manifest(args.data, part_id=args.part, as_of=args.at)
    # Неизвестное обозначение конструкторской ревизии не выводим из номера команды.
    context = c.RunContext(run_id=uuid4(), part_id=manifest.part_id, revision=args.revision,
                           as_of=manifest.as_of, dataset_version=manifest.dataset_version,
                           parent_run_id=args.parent_run)
    rules, geometry, forecast = initial_requests(context, manifest)
    messages = {"context": context, "manifest": manifest, "rules-in": rules,
                "geometry-in": geometry, "forecast-in": forecast}
    with new_directory(args.out) as folder:
        for name, message in messages.items():
            (folder / f"{name}.json").write_text(message.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(f"{context.run_id}  {context.part_id}  {len(manifest.files)} файлов  {args.out}")


def read_run(directory: Path):
    context = c.RunContext.model_validate_json((directory / "context.json").read_bytes())
    manifest = DatasetManifest.model_validate_json((directory / "manifest.json").read_bytes())
    if dataset_digest(manifest.part_id, manifest.files) != context.dataset_version:
        raise ValueError("Хеш входных файлов не соответствует версии запуска.")
    initial_requests(context, manifest)
    return context, manifest


def register(args):
    from .storage import register_run
    context, manifest = read_run(args.run)
    dsn = os.environ.get("CNC_DATABASE_URL")
    if not dsn:
        raise ValueError("Задайте CNC_DATABASE_URL для подключения к PostgreSQL.")
    register_run(dsn, manifest, context)
    print(f"Запуск {context.run_id} зарегистрирован в PostgreSQL.")


def _sketch_operations(args) -> tuple[str, ...] | None:
    if args.sketches is None:
        return ()
    return tuple(args.sketches) or None


def _print_sketch_issues(package: c.ExportOutput) -> None:
    for issue in package.sketch_issues:
        print(f"КЭ: {issue.message}", file=sys.stderr)


def run_one(args):
    context, manifest = read_run(args.run)
    request = INTERFACES[args.role][0].model_validate_json(args.request.read_bytes())
    if request.context != context:
        raise ValueError("Сообщение принадлежит другому запуску. Используйте соответствующий --run.")
    with new_directory(args.out) as output_dir:
        if args.sketches is not None and args.role != "export":
            raise ValueError("Параметр --sketches применяется к агенту export.")
        files = RunFiles(args.data.resolve(), manifest, output_dir, _sketch_operations(args))
        run = getattr(agents.bind(files), args.role)
        response = run(request)
        validate_response(request, response, INTERFACES[args.role][1])
        (output_dir / "response.json").write_text(response.model_dump_json(indent=2) + "\n",
                                                 encoding="utf-8")
    if isinstance(response, c.ExportOutput):
        _print_sketch_issues(response)
    print(args.out / "response.json")


def ask_rules(args):
    context, manifest = read_run(args.run)
    base, _, _ = initial_requests(context, manifest)
    request = c.RulesInput.model_validate({**base.model_dump(), "question_method": args.method,
                                          "technologist_question": args.question})
    with new_directory(args.out) as out:
        output = agents.bind(RunFiles(args.data.resolve(), manifest, out)).rules(request)
        validate_response(request, output, c.RulesOutput)
        (out / "request.json").write_text(request.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out / "response.json").write_text(output.model_dump_json(indent=2) + "\n", encoding="utf-8")
    answer = output.question_answer
    print(f"{answer.method} · {answer.status}")
    for rule in answer.matches:
        print(f"{rule.source.file_id} / {rule.source.locator} — {rule.quote}")
    if answer.note:
        print(answer.note)
    if output.issues:
        print("В этой редакции есть вопросы к технологу. Основания приведены в response.json.")
    print(args.out / "response.json")
    return 0 if answer.status in {"answered", "no_answer"} else 2


def review_and_export(args):
    context, manifest = read_run(args.run)
    request = c.ReviewInput.model_validate_json(args.request.read_bytes())
    forecast = c.ForecastOutput.model_validate_json(args.forecast.read_bytes())
    if request.context != context or forecast.context != context:
        raise ValueError("Маршрут, прогноз и манифест должны принадлежать одному запуску.")

    with new_directory(args.out) as destination:
        roles = agents.bind(RunFiles(args.data.resolve(), manifest, destination, _sketch_operations(args)))
        review = roles.review(request)
        validate_response(request, review, c.ReviewOutput)

        def save(name, message):
            (destination / name).write_text(message.model_dump_json(indent=2) + "\n", encoding="utf-8")

        save("04-review-out.json", review)
        if review.status == "approved":
            handoff = make_export_input(request, review, forecast)
            save("05-export-in.json", handoff)
            package = roles.export(handoff)
            validate_response(handoff, package, c.ExportOutput)
            save("response.json", package)
            _print_sketch_issues(package)
    print(f"{review.status}: {args.out}")
    for issue in review.issues:
        print(f"{issue.operation_number or 'Маршрут'} · {issue.code}: {issue.message}")
    return 0 if review.status == "approved" else 2


def run_workflow(args):
    context, manifest = read_run(args.run)
    from_route_request = args.command == "route-export"
    if not from_route_request and context.purpose == "fixture":
        raise ValueError("Эти сообщения предназначены для проверки отдельных агентов. Для расчёта используйте init.")
    with new_directory(args.out) as out:
        files = RunFiles(args.data.resolve(), manifest, out, _sketch_operations(args))
        roles = agents.bind(files)
        trace_dir = out / "trace"
        trace_dir.mkdir()

        def write_trace(stage, attempt, request, response):
            name = f"{stage}-{attempt:02d}"
            (trace_dir / f"{name}-in.json").write_text(request.model_dump_json(indent=2), encoding="utf-8")
            (trace_dir / f"{name}-out.json").write_text(response.model_dump_json(indent=2), encoding="utf-8")

        if not from_route_request:
            for name, model in (("context", context), ("manifest", manifest)):
                (out / f"{name}.json").write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")
            result = run_pipeline(roles, *initial_requests(context, manifest), observe=write_trace)
        else:
            payload = json.loads(args.request.read_bytes())
            if not isinstance(payload, dict) or c.RunContext.model_validate(payload.get("context")) != context:
                raise ValueError("Вход агента 3 и манифест должны принадлежать одному запуску.")
            rules_in, geometry_in, _ = initial_requests(context, manifest)
            if args.read_rules:
                registered_job = rules_in.model_dump()["job"]
                if "job" in payload and c.Job.model_validate(payload["job"]).model_dump() != registered_job:
                    raise ValueError("Задание для выбора правил расходится с зарегистрированным A03.")
                parsed_rules = roles.rules(rules_in)
                validate_response(rules_in, parsed_rules, c.RulesOutput)
                payload["job"] = registered_job
                payload["rules"] = parsed_rules.model_dump()
            if args.read_step:
                geometry = roles.geometry(geometry_in)
                validate_response(geometry_in, geometry, c.GeometryOutput)
                payload["geometry"] = geometry.model_dump()
            plan = c.RouteInput.model_validate(payload)
            added = [name.strip() for name in args.unavailable]
            if set(added).difference(plan.unavailable_machine_ids):
                ids = tuple(dict.fromkeys((*plan.unavailable_machine_ids, *added)))
                context = context.model_copy(update={"parent_run_id": context.run_id, "run_id": uuid4()})
                payload = plan.model_dump()
                for snapshot in (payload, payload["rules"], payload["geometry"], payload["forecast"]):
                    snapshot["context"] = context
                plan = c.RouteInput.model_validate({**payload, "unavailable_machine_ids": ids})
            if args.read_rules:
                write_trace("rules", 1, rules_in.model_copy(update={"context": context}), plan.rules)
            if args.read_step:
                write_trace("geometry", 1, geometry_in.model_copy(update={"context": context}), plan.geometry)
            for name, model in (("context", plan.context), ("manifest", manifest)):
                (out / f"{name}.json").write_text(model.model_dump_json(indent=2) + "\n", encoding="utf-8")
            (trace_dir / "forecast-01-out.json").write_text(plan.forecast.model_dump_json(indent=2) + "\n",
                                                            encoding="utf-8")
            result = run_route_pipeline(roles, plan, observe=write_trace)
        if result.export is not None:
            (out / "response.json").write_text(result.export.model_dump_json(indent=2) + "\n", encoding="utf-8")
            _print_sketch_issues(result.export)
        summary = {"status": result.status, "attempts": result.attempts, "reason": result.reason,
                   "issues": [issue.model_dump(mode="json") for issue in result.issues]}
        (out / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{result.status}: {args.out}")
    if result.status != "completed":
        print(result.reason)
    return 0 if result.status == "completed" else 2


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    cmd = parser.add_subparsers(dest="command", required=True)
    init = cmd.add_parser("init", help="Зарегистрировать файлы участника и подготовить входы ролей 1, 2, 6")
    init.add_argument("--data", type=Path, required=True)
    init.add_argument("--part", required=True)
    init.add_argument("--revision", required=True, help="Метка версии, которую задаёт команда")
    init.add_argument("--at", type=datetime.fromisoformat, help="ISO 8601 с поясом; по умолчанию из A03")
    init.add_argument("--parent-run", type=UUID)
    init.add_argument("--out", type=Path, required=True)

    demo = cmd.add_parser("example", help="Создать синтетический обмен всех шести ролей")
    demo.add_argument("--out", type=Path, required=True)
    demo.add_argument("--from-run", type=Path, help="Подготовить изолированные входы для ролей на справочниках NP-04")
    formats = cmd.add_parser("schemas", help="Выгрузить 12 JSON Schema")
    formats.add_argument("--out", type=Path, required=True)
    check = cmd.add_parser("validate", help="Проверить JSON независимо от реализации агента")
    check.add_argument("role", choices=INTERFACES)
    check.add_argument("direction", choices=("in", "out"))
    check.add_argument("file", type=Path)
    single = cmd.add_parser("agent", help="Вызвать одну подключённую реализацию на её JSON-входе")
    single.add_argument("role", choices=INTERFACES)
    single.add_argument("--run", required=True, type=Path)
    single.add_argument("--data", required=True, type=Path)
    single.add_argument("--request", required=True, type=Path)
    single.add_argument("--out", required=True, type=Path)
    ask = cmd.add_parser("ask-rules", help="Найти в A04 пункты по вопросу технолога")
    ask.add_argument("--run", required=True, type=Path)
    ask.add_argument("--data", required=True, type=Path)
    ask.add_argument("--question", required=True)
    ask.add_argument("--method", choices=("search", "local", "alice"), default="search")
    ask.add_argument("--out", required=True, type=Path)
    pair = cmd.add_parser("review-export", help="Проверить маршрут агентом 4 и выпустить карты агентом 5")
    pair.add_argument("--run", required=True, type=Path, help="Каталог с context.json и manifest.json")
    pair.add_argument("--data", required=True, type=Path, help="Распакованный комплект участника")
    pair.add_argument("--request", required=True, type=Path, help="Входной JSON агента 4")
    pair.add_argument("--forecast", required=True, type=Path, help="Готовый прогноз агента 6")
    pair.add_argument("--out", required=True, type=Path, help="Новый каталог результата")
    routed = cmd.add_parser("route-export", help="Построить маршрут, проверить переходы и выпустить карты")
    routed.add_argument("--run", required=True, type=Path, help="Каталог с context.json и manifest.json")
    routed.add_argument("--data", required=True, type=Path, help="Распакованный комплект участника")
    routed.add_argument("--request", required=True, type=Path, help="JSON с результатами ролей 1, 2 и 6 для агента 3")
    routed.add_argument("--out", required=True, type=Path, help="Новый каталог результата")
    routed.add_argument("--read-rules", action="store_true",
                        help="Прочитать A04 и инструкции A07_01 агентом 1. Поле rules в --request необязательно.")
    routed.add_argument("--read-step", action="store_true",
                        help="Запустить агента 2 по A01/A02. В --request нужны правила и прогноз, геометрия необязательна")
    routed.add_argument("--unavailable", nargs="+", action="extend", default=[], metavar="ID",
                        help="Дополнительно исключить рабочие места для этого расчёта")
    full = cmd.add_parser("run", help="Вызвать шесть подключённых реализаций")
    full.add_argument("--run", required=True, type=Path)
    full.add_argument("--data", required=True, type=Path)
    full.add_argument("--out", required=True, type=Path)
    for command in (single, pair, routed, full):
        command.add_argument("--sketches", nargs="*", metavar="НОМЕР",
                             help="КЭ по номерам операций. Без номеров: карман и чистовое отверстие.")
    db = cmd.add_parser("register", help="Зарегистрировать подготовленный запуск в общей PostgreSQL")
    db.add_argument("--run", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            init_run(args)
        elif args.command == "schemas":
            with new_directory(args.out) as folder:
                for role, models in INTERFACES.items():
                    for direction, model in zip(("in", "out"), models):
                        schema = json.dumps(model.model_json_schema(), indent=2, ensure_ascii=False)
                        (folder / f"{role}-{direction}.schema.json").write_text(schema + "\n", encoding="utf-8")
            print(f"Контракты v{c.SCHEMA_VERSION}: {args.out}")
        elif args.command == "validate":
            request_model, response_model = INTERFACES[args.role]
            model = response_model if args.direction == "out" else request_model
            message = model.model_validate_json(args.file.read_bytes())
            print(f"{model.__name__}: OK, run_id={message.context.run_id}")
        elif args.command == "example":
            if args.from_run:
                context, manifest = read_run(args.from_run)
                output = run_example(args.out, manifest=manifest, parent_context=context)
            else:
                output = run_example(args.out)
            print(f"Учебный обмен завершён: {output.context.run_id}  {args.out}")
        elif args.command == "ask-rules":
            return ask_rules(args)
        elif args.command == "review-export":
            return review_and_export(args)
        elif args.command in {"run", "route-export"}:
            return run_workflow(args)
        elif args.command == "register":
            register(args)
        else:
            run_one(args)
    except (ValueError, OSError, NotImplementedError, ImportError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
