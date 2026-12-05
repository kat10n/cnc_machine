#!/usr/bin/env python3
"""Локальное рабочее окно технолога и консольный отчёт по тому же расчёту."""
import argparse
from datetime import datetime
from pathlib import Path

from forecast import AS_OF, MACHINES, assess, default_folder, load_workshop, risk_text


def verification(workshop):
    m = workshop.metrics
    return (f"Обучение: {m['train']} наблюдений. Проверка: {m['valid']}. "
            f"Верные тревоги: {m['tp']}, ложные: {m['fp']}, "
            f"пропущенные положительные наблюдения: {m['fn']}.")


def desktop(workshop, initial_op, disabled, api_url):
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk
    from rule_panel import RulePanel

    def label(text, style=None):
        item = Gtk.Label(label=text, xalign=0)
        item.set_wrap(True)
        if style:
            item.add_css_class(style)
        return item

    class Window(Gtk.ApplicationWindow):
        def __init__(self, app):
            super().__init__(application=app, title="Рабочее место технолога")
            self.set_default_size(920, 540)
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
            outer.set_margin_top(24)
            outer.set_margin_bottom(22)
            outer.set_margin_start(28)
            outer.set_margin_end(28)
            scroller = Gtk.ScrolledWindow()
            scroller.set_child(outer)
            self.set_child(scroller)

            outer.append(label("Выбор оборудования", "page-title"))
            outer.append(label(f"{workshop.as_of:%d.%m.%Y, %H:%M %z}    ·    "
                               "Риск нового отказа на 24 часа    ·    Учебный цех", "subtle"))

            form = Gtk.Box(spacing=14)
            form.append(label("Операция"))
            self.ops = list(workshop.operations)
            names = [f"{code}   {workshop.operations[code]['operation_name']}" for code in self.ops]
            self.selector = Gtk.DropDown.new_from_strings(names)
            self.selector.set_hexpand(True)
            self.selector.set_selected(self.ops.index(initial_op))
            form.append(self.selector)
            outer.append(form)

            self.grid = Gtk.Grid(column_spacing=14, row_spacing=13)
            self.grid.add_css_class("data-panel")
            for col, name in enumerate(("Станок", "Доступен¹", "Риск за 24 ч", "Оценка операции")):
                self.grid.attach(label(name, "subtle"), col, 0, 1, 1)
            self.checks, self.scores, self.reasons = {}, {}, {}
            for i, machine in enumerate(MACHINES, 1):
                name = label(machine, "machine-name")
                name.set_tooltip_text(workshop.machines[machine]["equipment_type"])
                self.grid.attach(name, 0, i, 1, 1)
                check = Gtk.CheckButton()
                available = workshop.machines[machine]["available"].lower() == "yes"
                check.set_active(available and machine not in disabled)
                check.set_sensitive(available)
                check.set_tooltip_text(f"Доступность {machine} в текущем сценарии")
                self.grid.attach(check, 1, i, 1, 1)
                self.checks[machine] = check
                self.scores[machine], self.reasons[machine] = label(""), label("")
                self.reasons[machine].set_hexpand(True)
                self.grid.attach(self.scores[machine], 2, i, 1, 1)
                self.grid.attach(self.reasons[machine], 3, i, 1, 1)
            outer.append(self.grid)
            outer.append(label("¹ Измените доступность, чтобы пересчитать выбор в этом окне.", "subtle"))
            self.decision = label("", "decision")
            outer.append(self.decision)

            details = Gtk.Expander(label="Показания и проверка модели")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
            box.set_margin_top(10)
            for machine in MACHINES:
                state, (load, temp, vib, warnings) = workshop.snapshots[workshop.as_of][machine]
                box.append(label(f"{machine}   {state}    •    нагрузка {load:g} %    •    "
                                 f"{temp:g} °C    •    вибрация {vib:g} мм/с    •    предупреждений {warnings:g}"))
            box.append(label(verification(workshop)))
            box.append(label("Источник — A08/A09. Проверка по времени, порог тревоги 0,5. "
                             "Оценка риска получена на синтетических данных."))
            details.set_child(box)
            outer.append(details)
            outer.append(RulePanel(api_url))
            self.selector.connect("notify::selected", self.update_decision)
            for check in self.checks.values():
                check.connect("toggled", self.update_decision)
            self.update_decision()

        def update_decision(self, *_):
            op = self.ops[self.selector.get_selected()]
            disabled_now = [m for m, check in self.checks.items() if not check.get_active()]
            rows, decision = assess(workshop, op, workshop.as_of, disabled_now)
            for r in rows:
                machine = r["machine"]
                self.scores[machine].set_text(risk_text(r["risk"]))
                self.reasons[machine].set_text(r["status"] or "Допустим по A05")
            self.decision.set_text(decision)

    def activate(app):
        display = Gdk.Display.get_default()
        css = Gtk.CssProvider()
        css.load_from_data(b"""
        .page-title {font-size:26px; font-weight:700;}
        .subtle {opacity:.78; font-size:13px;}
        .machine-name {font-weight:700;}
        .data-panel {padding:16px; border:1px solid alpha(currentColor,.20); border-radius:9px;}
        .decision {font-weight:600; padding:12px; background:alpha(#389b84,.14); border-radius:7px;}
        """)
        Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        window = Window(app)
        window.present()

    app = Gtk.Application()
    app.connect("activate", activate)
    return app.run([])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, help="Папка одной команды или её общих материалов")
    parser.add_argument("--report", action="store_true", help="Вывести результат в терминал")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000", help="Адрес API расчётов для вопросов по A04")
    parser.add_argument("--operation", default="OP30", help="Код операции A05, по умолчанию OP30")
    parser.add_argument("--unavailable", nargs="+", choices=MACHINES, default=[])
    parser.add_argument("--at", type=datetime.fromisoformat, default=AS_OF, help="Момент из A08 в формате ISO 8601 с часовым поясом")
    args = parser.parse_args()
    try:
        workshop = load_workshop(args.data or default_folder(), args.at)
        if args.operation not in workshop.operations:
            raise ValueError("Выберите операцию обработки из A05: " + ", ".join(workshop.operations))
        if args.report:
            print(f"{workshop.operations[args.operation]['operation_name']} · {args.at.isoformat()} · 24 часа")
            rows, decision = assess(workshop, args.operation, args.at, args.unavailable)
            for r in rows:
                print(r["machine"], risk_text(r["risk"]), r["status"] or "Допустим по A05", sep="  ")
            print(decision)
            print(verification(workshop))
            return 0
        return desktop(workshop, args.operation, args.unavailable, args.api_url)
    except (ValueError, KeyError, OSError, ImportError) as error:
        parser.exit(1, f"Не удалось выполнить расчёт или открыть окно: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
