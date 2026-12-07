"""Persistent projects, events, routines, files and evidence for the desktop."""
import ctypes
import json
import logging
import os
import re
import select
import shutil
import struct
import subprocess
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from urllib3.exceptions import HTTPError

from storage import DATA, add_item, database
from webtools import evidence, public_page

LOG = logging.getLogger(__name__)
FILE_LOCK = threading.Lock()
RUN_LOCK = threading.Lock()
FIELDS = {
    "checkpoint": {"project", "next", "decisions", "questions", "path", "url"},
    "context": {"event", "target", "quiet"},
    "routine": {"steps", "schedule", "event", "target"},
    "monitor": {"url", "mode", "minutes"},
    "capture": {"text", "path", "url"},
    "decision": {"criteria", "choice", "urls", "evidence"},
    "agenda": {"start", "end", "place", "notes"},
}
INTERNAL_KINDS = {"move", "focus", "alert"}


def text(data, key, limit=4000):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError(f"Campo inválido: {key}.")
    return value.strip()


def url(value):
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("Informe um endereço HTTP ou HTTPS.")
    return value


def now():
    return int(time.time())


def fold(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value.casefold())
                   if not unicodedata.combining(c))


def decoded(row):
    return dict(row, data=json.loads(row["data"]))


def records(db, kind=None):
    if kind:
        rows = db.execute("SELECT * FROM records WHERE kind=? ORDER BY updated_at DESC,id DESC", (kind,))
    else:
        rows = db.execute("SELECT * FROM records ORDER BY updated_at DESC,id DESC LIMIT 600")
    return [decoded(row) for row in rows]


def find_record(db, record_id, kind=None):
    row = db.execute("SELECT * FROM records WHERE id=?", (record_id,)).fetchone()
    if not row or (kind and row["kind"] != kind):
        raise ValueError("Registro não encontrado.")
    return decoded(row)


def set_record(db, kind, title, data, next_at=None, record_id=None):
    packed = json.dumps(data, ensure_ascii=False)
    if record_id is None:
        return db.execute("INSERT INTO records(kind,title,data,next_at) VALUES(?,?,?,?)",
                          (kind, title, packed, next_at)).lastrowid
    db.execute("UPDATE records SET title=?,data=?,next_at=?,updated_at=unixepoch() WHERE id=? AND kind=?",
               (title, packed, next_at, record_id, kind))
    return record_id


def log(db, kind, title, detail):
    db.execute("INSERT INTO activity(kind,title,detail) VALUES(?,?,?)", (kind, title, detail))


def get_pref(db, key, default):
    item = db.execute("SELECT value FROM preferences WHERE key=?", (key,)).fetchone()
    return json.loads(item["value"]) if item else default


def set_pref(db, key, value):
    db.execute("INSERT INTO preferences VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, json.dumps(value, ensure_ascii=False)))


def roots(db):
    home = Path.home().resolve()
    result = []
    for value in get_pref(db, "folders", []):
        path = Path(value).expanduser().resolve()
        if path.is_relative_to(home) and path != home and path.is_dir():
            result.append(path)
    return result


def approved_path(db, value, directory=False):
    path = Path(value).expanduser().resolve(strict=True)
    if not any(path.is_relative_to(root) for root in roots(db)):
        raise ValueError("Escolha um caminho em uma das pastas habilitadas.")
    if not (path.is_dir() if directory else path.is_dir() or path.is_file()):
        raise ValueError("Caminho incompatível.")
    return path


def configure_folders(db, value):
    home = Path.home().resolve()
    folders = []
    for line in value.splitlines()[:12]:
        if not line.strip():
            continue
        path = Path(line.strip()).expanduser().resolve(strict=True)
        if not path.is_dir() or path == home or not path.is_relative_to(home):
            raise ValueError("Escolha subpastas existentes da sua pasta pessoal.")
        folders.append(str(path))
    set_pref(db, "folders", list(dict.fromkeys(folders)))


def launch(target):
    subprocess.Popen(["xdg-open", target], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def open_local(db, value):
    path = approved_path(db, value)
    launch(str(path))
    log(db, "open", path.name, str(path))


def file_search(db, query):
    query = query.strip()
    if not query:
        return []
    found = {}
    index = shutil.which("baloosearch6") or shutil.which("baloosearch")
    for root in roots(db):
        if index:
            try:
                result = subprocess.run([index, "-l", "25", "-d", str(root), "--", query],
                                        capture_output=True, text=True, timeout=3)
                for line in result.stdout.splitlines():
                    path = Path(line.removeprefix("file://"))
                    if path.is_absolute() and path.is_file() and path.resolve().is_relative_to(root):
                        found[str(path)] = {"title": path.name, "path": str(path), "match": "Baloo"}
            except (OSError, subprocess.SubprocessError):
                LOG.info("Índice Baloo indisponível", exc_info=True)
        for count, (folder, directories, files) in enumerate(os.walk(root, followlinks=False)):
            directories[:] = [name for name in directories if not name.startswith(".")]
            if count >= 1800 or len(found) >= 40:
                break
            for name in files:
                path = Path(folder) / name
                if fold(query) in fold(name) and not name.startswith(".") and not path.is_symlink():
                    found.setdefault(str(path), {"title": name, "path": str(path), "match": "Nome"})
                    if len(found) >= 40:
                        break
    return list(found.values())[:40]


def parse_clock(value):
    return datetime.strptime(value, "%H:%M").time()


def next_daily(clock, after=None, days=1):
    moment = datetime.now().astimezone() if after is None else datetime.fromtimestamp(after).astimezone()
    when = datetime.combine(moment.date(), parse_clock(clock))
    if when.timestamp() <= moment.timestamp():
        when += timedelta(days=days)
    return int(when.timestamp())


def repeat_after(due, cadence, moment):
    previous = datetime.fromtimestamp(due)
    delta = timedelta(days=1 if cadence == "daily" else 7)
    following = previous + delta
    if following.timestamp() <= moment:
        remaining = max(0, (datetime.fromtimestamp(moment).date() - following.date()).days // delta.days)
        following += remaining * delta
        if following.timestamp() <= moment:
            following += delta
    return int(following.timestamp())


def reminder_command(message):
    base = re.fullmatch(
        r"(?:me lembre|lembre-me|lembrete) (hoje|amanhã|todo dia|toda (?:segunda|terça|quarta|quinta|sexta|sábado|domingo)|\d{1,2}/\d{1,2}(?:/\d{4})?)\s*,?\s*(?:às|as)\s+(\d{1,2})(?:[:h](\d{2})?)?\s+(?:de\s+)?(.+)",
        message, re.I | re.S,
    )
    if not base:
        return None
    day, hours, minutes, description = base.groups()
    today = datetime.now()
    day = fold(day)
    cadence = ""
    when = today.replace(hour=int(hours), minute=int(minutes or 0), second=0, microsecond=0)
    if day == "amanha":
        when += timedelta(days=1)
    elif day == "todo dia":
        cadence = "daily"
        if when <= today:
            when += timedelta(days=1)
    elif day.startswith("toda "):
        cadence = "weekly"
        weekday = ["segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo"].index(day[5:])
        when += timedelta(days=(weekday - today.weekday()) % 7)
        if when <= today:
            when += timedelta(days=7)
    elif "/" in day:
        parts = list(map(int, day.split("/")))
        when = when.replace(day=parts[0], month=parts[1], year=parts[2] if len(parts) == 3 else today.year)
        if len(parts) == 2 and when <= today:
            when = when.replace(year=today.year + 1)
    if when <= today:
        raise ValueError("Escolha um horário futuro.")
    return int(when.timestamp()), cadence, description.strip()


def normalize_record(db, kind, raw):
    if kind not in FIELDS:
        raise ValueError("Tipo de registro inválido.")
    data = {key: text(raw, key, 6000 if key in {"text", "steps"} else 4000)
            for key in FIELDS[kind] - {"evidence"}}
    for key in ("url",):
        if data.get(key):
            url(data[key])
    if data.get("path"):
        data["path"] = str(approved_path(db, data["path"]))
    if kind == "checkpoint" and not (data["project"] and data["next"]):
        raise ValueError("Informe o projeto e o próximo passo.")
    if kind == "capture":
        if not any(data.values()):
            raise ValueError("Informe texto, URL ou arquivo.")
        if data["path"] and not data["text"]:
            path = Path(data["path"])
            if path.suffix.lower() in {".txt", ".md", ".csv", ".log", ".json"}:
                with path.open(encoding="utf-8", errors="replace") as source:
                    data["text"] = source.read(6000)
            elif path.suffix.lower() == ".pdf" and shutil.which("pdftotext"):
                result = subprocess.run(["pdftotext", "-f", "1", "-l", "3", str(path), "-"],
                                        capture_output=True, text=True, timeout=6)
                data["text"] = result.stdout[:6000] if result.returncode == 0 else ""
        if data["url"] and not data["text"]:
            try:
                data["text"] = public_page(data["url"])["text"][:6000]
            except (OSError, ValueError, HTTPError):
                LOG.info("Foi possível guardar somente o endereço da captura.")
    if kind in {"context", "routine"} and data["event"]:
        if data["event"] not in {"folder", "focus-end"}:
            raise ValueError("Escolha um evento conhecido.")
        if data["event"] == "folder":
            data["target"] = str(approved_path(db, data["target"], directory=True))
    if kind == "context" and not data["event"]:
        raise ValueError("Escolha o evento que dispara o lembrete.")
    if kind == "routine":
        actions = [line.strip() for line in data["steps"].splitlines() if line.strip()]
        if not actions or len(actions) > 12:
            raise ValueError("Informe entre 1 e 12 ações.")
        for line in actions:
            action, _, value = line.partition(" ")
            if action not in {"abrir", "app", "site", "anotar", "foco"} or not value.strip():
                raise ValueError(f"Ação desconhecida: {line}.")
            if action == "abrir":
                approved_path(db, value)
            if action == "site":
                url(value)
            if action == "foco" and (not value.isdecimal() or not 1 <= int(value) <= 480):
                raise ValueError("Foco aceita entre 1 e 480 minutos.")
            if action == "app":
                from assistant import APPS
                if value.casefold() not in APPS:
                    raise ValueError("Informe um aplicativo conhecido em Ajuda.")
        data["steps"] = "\n".join(actions)
    if kind == "monitor":
        url(data["url"])
        if data["mode"] not in {"change", "price"}:
            raise ValueError("Selecione o tipo de monitoramento.")
        if not data["minutes"].isdecimal() or not 15 <= int(data["minutes"]) <= 43200:
            raise ValueError("Use um intervalo entre 15 e 43200 minutos.")
    if kind == "decision":
        links = [url(line.strip()) for line in data["urls"].splitlines() if line.strip()]
        if not 1 <= len(links) <= 5:
            raise ValueError("Informe entre uma e cinco fontes.")
        data["urls"] = "\n".join(links)
    if kind == "agenda":
        start = datetime.fromisoformat(data["start"])
        end = datetime.fromisoformat(data["end"]) if data["end"] else start
        if end < start:
            raise ValueError("O fim do compromisso precisa ser após o início.")
    return data


def save_record(db, kind, title, raw, record_id=None):
    if not title:
        raise ValueError("Informe um título.")
    old = find_record(db, record_id, kind) if record_id else {"data": {}}
    data = normalize_record(db, kind, raw)
    next_at = None
    if kind == "routine" and data["schedule"]:
        next_at = next_daily(data["schedule"])
    if kind == "monitor":
        next_at = now()
        if all(old["data"].get(key) == data[key] for key in ("url", "mode")):
            data["last"] = old["data"].get("last")
    if kind == "decision" and old["data"].get("urls") == data["urls"]:
        data["evidence"] = old["data"].get("evidence", [])
    if kind == "context":
        data["quiet"] = data["quiet"] in {"sim", "true", "1"}
    return set_record(db, kind, title, data, next_at, record_id)


def notify(title, body):
    subprocess.run(["notify-send", "--app-name=Teraps", "--", title[:100], body[:1300]],
                   check=True, timeout=6, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def alert(db, title, reason, context_id=None, deliver_at=None):
    data = {"reason": reason, "context_id": context_id, "done": False}
    return set_record(db, "alert", title, data, deliver_at if deliver_at is not None else now())


def focus_active(db):
    return db.execute("SELECT 1 FROM records WHERE kind='focus' AND next_at>?", (now(),)).fetchone() is not None


def start_focus(db, minutes):
    db.execute("DELETE FROM records WHERE kind='focus'")
    return set_record(db, "focus", "Sessão de foco", {}, now() + minutes * 60)


def event(event_kind, target):
    pending_routines = []
    reason = f"A pasta {target} foi aberta." if event_kind == "folder" else "Sua sessão de foco terminou."
    with database() as db:
        for kind in ("context", "routine"):
            for row in records(db, kind):
                data = row["data"]
                if data.get("event") != event_kind or (event_kind == "folder" and target != data["target"]):
                    continue
                if data.get("disabled") or now() - data.get("last_trigger", 0) < 90:
                    continue
                data["last_trigger"] = now()
                set_record(db, kind, row["title"], data, row["next_at"], row["id"])
                if kind == "context":
                    alert(db, row["title"], reason, row["id"], 0 if data["quiet"] and focus_active(db) else None)
                else:
                    pending_routines.append(row["id"])
    for record_id in pending_routines:
        execute_routine(record_id, reason)


def end_focus():
    with database() as db:
        cursor = db.execute("DELETE FROM records WHERE kind='focus'")
        if not cursor.rowcount:
            return
        db.execute("UPDATE records SET next_at=? WHERE kind='alert' AND next_at=0", (now(),))
        alert(db, "Sessão de foco encerrada", "Seu temporizador de foco terminou.")
    event("focus-end", "")


def run_step(action, value):
    if action == "app":
        from assistant import APPS
        subprocess.Popen(APPS[value.casefold()], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    elif action == "site":
        launch(url(value))
    else:
        with database() as db:
            if action == "abrir":
                open_local(db, value)
            elif action == "anotar":
                add_item(db, "note", value)
            elif action == "foco":
                start_focus(db, int(value))


def execute_routine(record_id, reason):
    with RUN_LOCK:
        with database() as db:
            row = find_record(db, record_id, "routine")
        results = [reason]
        for line in row["data"]["steps"].splitlines():
            action, _, value = line.partition(" ")
            try:
                run_step(action, value)
                results.append(f"Feito: {line}")
            except (OSError, ValueError, KeyError) as error:
                results.append(f"Falhou: {line} ({error})")
        with database() as db:
            log(db, "routine", row["title"], "\n".join(results))
        return "\n".join(results)


def folder_events():
    """Observe directory opens in explicitly selected folders using Linux inotify."""
    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "inotify_init1"):
        return
    fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
    if fd < 0:
        LOG.error("Não foi possível iniciar inotify.")
        return
    watches = {}
    try:
        while True:
            try:
                with database() as db:
                    wanted = {row["data"]["target"] for kind in ("context", "routine") for row in records(db, kind)
                              if row["data"].get("event") == "folder" and not row["data"].get("disabled")}
                    wanted = {name for name in wanted if any(Path(name).is_relative_to(root) for root in roots(db))}
                for wd, path in list(watches.items()):
                    if path not in wanted:
                        libc.inotify_rm_watch(fd, wd)
                        del watches[wd]
                for path in wanted - set(watches.values()):
                    wd = libc.inotify_add_watch(fd, os.fsencode(path), 0x20 | 0x01000000)
                    if wd >= 0:
                        watches[wd] = path
                if not select.select([fd], [], [], 2)[0]:
                    continue
                payload = os.read(fd, 65536)
                offset = 0
                while offset < len(payload):
                    wd, mask, _, length = struct.unpack_from("iIII", payload, offset)
                    offset += 16 + length
                    if mask & 0x8000:
                        watches.pop(wd, None)
                    elif mask & 0x20 and not length and wd in watches:
                        event("folder", watches[wd])
            except Exception:
                LOG.exception("Falha ao observar pastas")
                time.sleep(2)
    finally:
        os.close(fd)


def inspect_links(links, query=""):
    def inspect(link):
        try:
            return evidence(public_page(link), query)
        except (OSError, ValueError, RuntimeError, HTTPError) as error:
            return {"url": link, "error": str(error)}
    with ThreadPoolExecutor(max_workers=4) as executor:
        return list(executor.map(inspect, links))


def decision_check(record_id, baseline):
    with database() as db:
        record = find_record(db, record_id, "decision")
    data = record["data"]
    previous = {item["requested"]: item for item in data.get("evidence", [])}
    links = data["urls"].splitlines()
    comparison = []
    for link, result in zip(links, inspect_links(links, data["criteria"]), strict=True):
        old = previous.get(link)
        result["requested"] = link
        if "error" in result:
            change = "Fonte indisponível"
        elif not old or "error" in old:
            change = "Sem referência anterior"
        elif old["fingerprint"] == result["fingerprint"] and (
                old["price"], old["currency"]) == (result["price"], result["currency"]):
            change = "Sem mudança detectada"
        else:
            change = "O conteúdo ou preço mudou"
        comparison.append({"before": old, "current": result, "change": change})
    with database() as db:
        current = find_record(db, record_id, "decision")
        if current["data"]["urls"] != data["urls"] or current["data"]["criteria"] != data["criteria"]:
            raise ValueError("A decisão mudou durante a consulta. Tente novamente.")
        if baseline:
            current["data"]["evidence"] = [entry["current"] for entry in comparison]
            current["data"]["checked_at"] = now()
            set_record(db, "decision", current["title"], current["data"], record_id=record_id)
        log(db, "decision", current["title"], "Referência salva" if baseline else "Comparada com a referência")
    return comparison


def check_monitor(record_id):
    with database() as db:
        row = find_record(db, record_id, "monitor")
    data = row["data"]
    checked = inspect_links([data["url"]], row["title"])[0]
    with database() as db:
        current = find_record(db, record_id, "monitor")
        if current["data"] != data:
            return current["data"]
        last = data.get("last")
        if "error" in checked:
            data["error"] = checked["error"]
        elif data["mode"] == "price" and checked["price"] is None:
            data["error"] = "A página não informou um preço estruturado."
        else:
            data.pop("error", None)
            if last and data["mode"] == "change" and last["fingerprint"] != checked["fingerprint"]:
                alert(db, row["title"], f"Mudança detectada no texto de {checked['url']}.")
            if (last and data["mode"] == "price" and last["currency"] == checked["currency"] and
                    Decimal(checked["price"]) < Decimal(last["price"])):
                alert(db, row["title"],
                      f"Preço caiu de {last['currency']} {last['price']} para {checked['price']}. {checked['url']}")
            data["last"] = checked
        data["checked_at"] = now()
        set_record(db, "monitor", row["title"], data, now() + int(data["minutes"]) * 60, record_id)
        return data


def deliver_due(moment):
    with database() as db:
        rows = db.execute(
            "SELECT * FROM items WHERE kind='reminder' AND due_at<=? AND notified_at IS NULL "
            "AND completed=0 ORDER BY due_at LIMIT 20", (moment,)
        ).fetchall()
        for row in rows:
            following = repeat_after(row["due_at"], row["recurrence"], moment) if row["recurrence"] else None
            cursor = db.execute(
                "UPDATE items SET due_at=?,notified_at=? WHERE id=? AND due_at=? AND notified_at IS NULL AND completed=0",
                (following or row["due_at"], None if following else moment, row["id"], row["due_at"]),
            )
            if cursor.rowcount:
                reason = "Seu lembrete agendado chegou ao horário."
                alert(db, row["content"], reason)
                log(db, "reminder", row["content"], reason)
        focus = db.execute("SELECT 1 FROM records WHERE kind='focus' AND next_at<=?", (moment,)).fetchone()
        due = db.execute(
            "SELECT * FROM records WHERE next_at BETWEEN 1 AND ? AND kind IN ('alert','routine','monitor') "
            "ORDER BY CASE kind WHEN 'alert' THEN 0 WHEN 'routine' THEN 1 ELSE 2 END,next_at LIMIT 16", (moment,)
        ).fetchall()
    if focus:
        end_focus()
    for row in map(decoded, due):
        try:
            if row["kind"] == "alert":
                notify(row["title"], row["data"]["reason"])
                row["data"]["done"] = True
                with database() as db:
                    set_record(db, "alert", row["title"], row["data"], record_id=row["id"])
            elif row["kind"] == "routine":
                with database() as db:
                    following = next_daily(row["data"]["schedule"])
                    updated = db.execute("UPDATE records SET next_at=? WHERE id=? AND next_at=?",
                                         (following, row["id"], row["next_at"])).rowcount
                if updated:
                    execute_routine(row["id"], "Horário programado.")
            else:
                check_monitor(row["id"])
        except (ValueError, OSError, subprocess.SubprocessError):
            LOG.warning("Falha na tarefa %s", row["id"], exc_info=True)


def scheduler():
    while True:
        try:
            deliver_due(now())
        except Exception:
            LOG.exception("Falha no processamento de tarefas")
        time.sleep(5)
