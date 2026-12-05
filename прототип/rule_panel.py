"""Вопросы по A04 и A07 выбранного расчёта. Сетевой обмен выполняется вне потока GTK."""
import json
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from threading import Thread
from urllib.parse import urlsplit

from gi.repository import GLib, Gtk


def api_json(api_url, path, payload=None):
    address = urlsplit(api_url)
    if (address.scheme not in ("http", "https") or not address.hostname
            or address.username or address.password or address.path.strip("/") or address.query or address.fragment):
        raise ValueError("Укажите адрес API цеха, например http://127.0.0.1:8000")
    transport = HTTPSConnection if address.scheme == "https" else HTTPConnection
    connection = transport(address.hostname, address.port, timeout=500 if payload else 8)
    try:
        data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        connection.request("POST" if data else "GET", "/api/v1/runs" + path, data,
                           {"Content-Type": "application/json"})
        reply = connection.getresponse()
        if reply.status != 200:
            if reply.status == 503:
                raise ValueError("Модель недоступна или вернула непроверяемый ответ. Повторите запрос.")
            raise ValueError(f"API вернул HTTP {reply.status}. Обновите список расчётов и повторите запрос.")
        return json.loads(reply.read())
    finally:
        connection.close()


class RulePanel(Gtk.Expander):
    def __init__(self, api_url):
        super().__init__(label="Спросить по документам A04 и A07")
        self.api_url = api_url.rstrip("/")
        self.runs = []
        self.busy = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10)
        self.set_child(box)
        self.controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(self.controls)
        row = Gtk.Box(spacing=8)
        self.controls.append(row)
        self.run_list = Gtk.DropDown.new_from_strings([])
        self.run_list.set_hexpand(True)
        row.append(self.run_list)
        refresh = Gtk.Button(label="Обновить расчёты")
        refresh.connect("clicked", self.refresh)
        row.append(refresh)
        self.controls.append(Gtk.LinkButton.new_with_label(self.api_url + "/docs", "Загрузить комплект через API"))
        self.method = Gtk.DropDown.new_from_strings(["Цитаты из A04 и A07", "Проверенные пункты A04 · модель", "Проверенные пункты A04 · поиск по словам"])
        self.controls.append(self.method)
        self.scope = Gtk.DropDown.new_from_strings(["Искать в A04 и A07", "Только A04", "Только A07"])
        self.controls.append(self.scope)
        self.method.connect("notify::selected", lambda *_: self.scope.set_visible(self.method.get_selected() == 0))
        self.entry = Gtk.Entry(placeholder_text="Вопрос по документам выбранного расчёта", max_length=2000)
        self.controls.append(self.entry)
        self.submit = Gtk.Button(label="Найти ответ", sensitive=False)
        self.controls.append(self.submit)
        self.submit.connect("clicked", self.ask)
        self.entry.connect("activate", self.ask)
        self.entry.connect("changed", self.update_submit)
        self.run_list.connect("notify::selected", self.clear_result)
        self.result = Gtk.Label(xalign=0, wrap=True, selectable=True)
        box.append(self.result)
        self.source = Gtk.Box(spacing=8, visible=False)
        box.append(self.source)
        self.connect("notify::expanded", self.opened)

    def opened(self, *_):
        if self.get_expanded() and not self.runs and not self.busy:
            self.refresh()

    def clear_result(self, *_):
        self.result.set_text("")
        self.source.set_visible(False)
        self.update_submit()

    def update_submit(self, *_):
        self.submit.set_sensitive(bool(self.entry.get_text().strip()) and self.run_list.get_selected() < len(self.runs))

    def background(self, wait_text, work, display):
        if self.busy:
            return
        self.busy = True
        self.controls.set_sensitive(False)
        self.source.set_visible(False)
        self.result.set_text(wait_text)

        def done(value, error):
            self.busy = False
            self.controls.set_sensitive(True)
            if error:
                self.result.set_text(error)
            else:
                display(value)
            self.update_submit()
            return GLib.SOURCE_REMOVE

        def run():
            try:
                value = work()
            except (OSError, ValueError, HTTPException, KeyError, TypeError) as exc:
                GLib.idle_add(done, None, f"Не удалось получить данные. Проверьте API {self.api_url}. {exc}")
            else:
                GLib.idle_add(done, value, None)

        Thread(target=run, daemon=True).start()

    def refresh(self, *_):
        def show(rows):
            self.runs = [r for r in rows if r["status"] in ("completed", "needs_engineer", "blocked")]
            names = [f"{r['part_id']} · {r['revision']} · {r['run_id'][:8]}" for r in self.runs]
            self.run_list.set_model(Gtk.StringList.new(names))
            self.result.set_text("" if names else "Загрузите комплект детали в API и дождитесь окончания расчёта.")

        self.background("Загружаю расчёты…", lambda: api_json(self.api_url, "?limit=100"), show)

    def ask(self, *_):
        index = self.run_list.get_selected()
        question = self.entry.get_text().strip()
        if self.busy or not question or index >= len(self.runs):
            return
        path = "/" + self.runs[index]["run_id"]
        method = self.method.get_selected()
        if method == 0:
            route = "/document-questions"
            payload = {"question": question, "scope": ("all", "A04", "A07")[self.scope.get_selected()]}
        else:
            route = "/rule-questions"
            payload = {"question": question, "method": ("local", "search")[method - 1]}

        def show(response):
            if method == 0:
                evidence = response["evidence"]
                heading = response["note"] or {"цитата": "Основание в документе",
                                              "да": "Да", "нет": "Нет"}[response["decision"]]
            else:
                answer = response["question_answer"]
                heading = answer["note"] or answer["model_id"]
                evidence = [{"ref": r["source"]["file_id"] + "/" + r["source"]["locator"],
                             "quote": r["quote"]} for r in answer["matches"]]
            chunks = [heading]
            sources = []
            for item in evidence:
                file_id, locator = item["ref"].split("/", 1)
                address = locator
                if locator.startswith("T") and "column" in item:
                    table, row = locator[1:].split("R")
                    address = f"таблица {table}, строка {row}, столбец {item['column']}"
                chunks.append(f"{file_id} / {address}\n{item['quote']}")
                if file_id not in sources:
                    sources.append(file_id)
            self.result.set_text("\n\n".join(chunks))
            while child := self.source.get_first_child():
                self.source.remove(child)
            for file_id in sources:
                url = f"{self.api_url}/api/v1/runs{path}/sources/{file_id}"
                self.source.append(Gtk.LinkButton.new_with_label(url, f"Открыть {file_id}"))
            self.source.set_visible(bool(sources))

        self.background("Ищу подтверждение в документах…", lambda: api_json(self.api_url, path + route, payload), show)
