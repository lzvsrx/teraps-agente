"""HTTP endpoints for the Teraps desktop panels."""
import json
import sqlite3
import subprocess
from datetime import datetime

from flask import Blueprint, Response, jsonify, request

import fileplans
import workspace as desk
from storage import database, items

api = Blueprint("desk", __name__, url_prefix="/api/desk")
TABLES = {
    "messages": ("id", "role", "content", "sources", "created_at"),
    "items": ("id", "kind", "content", "due_at", "notified_at", "scope", "origin", "expires_at",
              "recurrence", "completed"),
    "records": ("id", "kind", "title", "data", "next_at", "updated_at"),
    "activity": ("id", "kind", "title", "detail", "created_at"),
    "preferences": ("key", "value"),
}


def body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValueError("Envie um objeto JSON.")
    return data


def key(data):
    value = data.get("id")
    if type(value) is not int or value < 1:
        raise ValueError("Identificador inválido.")
    return value


@api.errorhandler(ValueError)
@api.errorhandler(OSError)
@api.errorhandler(subprocess.SubprocessError)
def user_error(error):
    return jsonify(error=str(error) or "Não foi possível concluir a operação."), 400


@api.get("/state")
def state():
    with database() as db:
        return jsonify(
            records=desk.records(db), folders=desk.get_pref(db, "folders", []),
            activity=[dict(row) for row in db.execute("SELECT * FROM activity ORDER BY id DESC LIMIT 80")],
            items=items(),
        )


@api.put("/folders")
def folders():
    with database() as db:
        desk.configure_folders(db, desk.text(body(), "folders", 8000))
    return jsonify(ok=True)


@api.get("/files")
def files():
    with database() as db:
        return jsonify(results=desk.file_search(db, request.args.get("q", "")[:150]))


@api.get("/history")
def history():
    query = request.args.get("q", "").strip()[:160]
    if not query:
        return jsonify(results=[])
    with database() as db:
        db.create_function("fold", 1, desk.fold, deterministic=True)
        needle = desk.fold(query)
        results = [
            {"title": "Você" if row["role"] == "user" else "Teraps",
             "summary": row["content"][:1500], "created": row["created_at"]}
            for row in db.execute(
                "SELECT role,content,created_at FROM messages WHERE instr(fold(content),?)>0 "
                "ORDER BY id DESC LIMIT 35", (needle,))
        ]
        for row in desk.records(db, "capture"):
            data = row["data"]
            if needle in desk.fold(" ".join([row["title"], *data.values()])):
                results.insert(0, {"title": row["title"], "summary": data["text"][:1500],
                                   "url": data["url"], "path": data["path"]})
    return jsonify(results=results[:50])


@api.post("/open")
def open_path():
    data = body()
    with database() as db:
        desk.open_local(db, desk.text(data, "path"))
    return jsonify(ok=True)


@api.post("/records")
def record():
    data = body()
    with database() as db:
        record_id = desk.save_record(db, desk.text(data, "kind"), desk.text(data, "title", 180),
                                     data, key(data) if data.get("id") is not None else None)
    return jsonify(id=record_id)


@api.delete("/records/<int:record_id>")
def remove_record(record_id):
    with database() as db:
        row = desk.find_record(db, record_id)
        if row["kind"] not in desk.FIELDS:
            raise ValueError("O registro faz parte do histórico de operações.")
        db.execute("DELETE FROM records WHERE id=?", (record_id,))
    return jsonify(ok=True)


@api.post("/action")
def action():
    data = body()
    operation = desk.text(data, "action")
    if operation == "focus-end":
        desk.end_focus()
        return jsonify(ok=True)
    if operation == "focus":
        minutes = data.get("minutes")
        if type(minutes) is not int or not 1 <= minutes <= 480:
            raise ValueError("Informe entre 1 e 480 minutos.")
        with database() as db:
            return jsonify(id=desk.start_focus(db, minutes))
    record_id = key(data)
    if operation == "routine":
        return jsonify(summary=desk.execute_routine(record_id, "Acionada manualmente."))
    if operation == "monitor":
        return jsonify(result=desk.check_monitor(record_id))
    if operation in {"baseline", "compare"}:
        return jsonify(results=desk.decision_check(record_id, operation == "baseline"))
    with database() as db:
        row = desk.find_record(db, record_id)
        info = row["data"]
        if operation == "resume" and row["kind"] == "checkpoint":
            if info["path"]:
                desk.open_local(db, info["path"])
            if info["url"]:
                desk.launch(desk.url(info["url"]))
            desk.log(db, "checkpoint", row["title"], info["next"])
            return jsonify(summary=info["next"])
        if row["kind"] == "alert" and operation in {"later", "now", "dismiss", "disable"}:
            if operation == "disable":
                context = desk.find_record(db, info.get("context_id"), "context")
                context["data"]["disabled"] = True
                desk.set_record(db, "context", context["title"], context["data"], record_id=context["id"])
            info["done"] = operation in {"dismiss", "disable"}
            desk.set_record(db, "alert", row["title"], info,
                            desk.now() + 900 if operation == "later" else desk.now() if operation == "now" else None,
                            record_id)
            return jsonify(ok=True)
    raise ValueError("Ação incompatível com esse registro.")


@api.post("/move")
def move():
    data = body()
    operation = desk.text(data, "action")
    if operation == "preview":
        return jsonify(id=fileplans.preview(desk.text(data, "source"), desk.text(data, "destination"),
                                           desk.text(data, "suffix", 20)))
    if operation in {"apply", "undo"}:
        return jsonify(result=fileplans.apply(key(data), operation == "undo"))
    raise ValueError("Escolha simular, executar ou desfazer.")


@api.post("/item")
def item():
    data = body()
    record_id = data.get("id")
    content = desk.text(data, "content")
    if not content:
        raise ValueError("Informe o conteúdo.")
    with database() as db:
        current = db.execute("SELECT * FROM items WHERE id=?", (record_id,)).fetchone() if record_id else None
        kind = current["kind"] if current else desk.text(data, "kind")
        if record_id and not current or kind not in {"note", "memory", "reminder"}:
            raise ValueError("Item inválido.")
        due = expires = None
        recurrence = scope = origin = ""
        completed = int(data.get("completed") is True)
        if kind == "reminder":
            due = int(datetime.fromisoformat(desk.text(data, "due")).timestamp())
            if not completed and due <= desk.now():
                if current and due == current["due_at"] and current["notified_at"]:
                    pass
                else:
                    raise ValueError("Escolha um horário futuro ou marque como concluído.")
            recurrence = desk.text(data, "recurrence")
            if recurrence not in {"", "daily", "weekly"}:
                raise ValueError("Recorrência inválida.")
        if kind == "memory":
            scope = desk.text(data, "scope", 180)
            origin = desk.text(data, "origin", 300) or "Painel Memória"
            expires = desk.text(data, "expires")
            expires = int(datetime.fromisoformat(expires).timestamp()) if expires else None
        notified = current["notified_at"] if current and not current["completed"] and due == current["due_at"] else None
        values = (kind, content, due, notified, scope, origin, expires, recurrence, completed)
        if record_id:
            db.execute("UPDATE items SET kind=?,content=?,due_at=?,notified_at=?,scope=?,origin=?,expires_at=?,"
                       "recurrence=?,completed=? WHERE id=?", (*values, record_id))
        else:
            db.execute("INSERT INTO items(kind,content,due_at,notified_at,scope,origin,expires_at,recurrence,completed) "
                       "VALUES (?,?,?,?,?,?,?,?,?)", values)
    return jsonify(items=items())


@api.get("/backup")
def export():
    with database() as db:
        db.execute("BEGIN")
        data = {table: [list(row) for row in db.execute(f"SELECT {','.join(columns)} FROM {table}")]
                for table, columns in TABLES.items()}
    return Response(json.dumps({"format": "teraps-2", "tables": data}, ensure_ascii=False),
                    mimetype="application/json", headers={"Content-Disposition": 'attachment; filename="teraps-backup.json"'})


@api.post("/restore")
def restore():
    raw = body()
    tables = raw.get("tables")
    if raw.get("format") != "teraps-2" or not isinstance(tables, dict) or tables.keys() != TABLES.keys():
        raise ValueError("O arquivo precisa ser um backup do Teraps no formato 2.")
    for table, columns in TABLES.items():
        rows = tables[table]
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != len(columns) or
            any(type(cell) not in {int, str, type(None)} for cell in row) for row in rows
        ):
            raise ValueError(f"Dados inválidos em {table}.")
    for row in tables["messages"]:
        sources = json.loads(row[3])
        if not isinstance(sources, list):
            raise ValueError("Fontes inválidas.")
        for source in sources:
            desk.url(source["url"])
    for row in tables["records"]:
        if row[1] not in desk.FIELDS.keys() | desk.INTERNAL_KINDS or not isinstance(json.loads(row[3]), dict):
            raise ValueError("Registro inválido no backup.")
    for row in tables["preferences"]:
        if row[0] not in {"folders", "draft"} or not isinstance(json.loads(row[1]), list if row[0] == "folders" else str):
            raise ValueError("Preferência inválida.")
    try:
        with desk.FILE_LOCK, desk.RUN_LOCK, database() as db:
            db.execute("BEGIN IMMEDIATE")
            for table, columns in TABLES.items():
                db.execute(f"DELETE FROM {table}")
                placeholders = ",".join("?" for _ in columns)
                db.executemany(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})", tables[table])
            for row in desk.records(db, "routine"):
                desk.normalize_record(db, "routine", row["data"])
    except (sqlite3.Error, TypeError, KeyError) as error:
        raise ValueError("O backup contém dados incompatíveis.") from error
    return jsonify(ok=True)


@api.post("/dictate")
def dictate():
    from desktop import toggle_capture
    return jsonify(toggle_capture())


@api.get("/audio")
def audio():
    from desktop import PIPER, VOICE_MODEL, microphone, recording_active
    return jsonify(device=microphone(), neural=PIPER.is_file() and VOICE_MODEL.is_file(), recording=recording_active())


@api.post("/draft")
def draft():
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        value = desk.get_pref(db, "draft", "")
        db.execute("DELETE FROM preferences WHERE key='draft'")
    return jsonify(text=value)


@api.get("/home")
def home_state():
    from home_integration import configuration
    config = configuration()
    return jsonify(url=config["url"], configured=bool(config["token"]), entities=config["entities"])


@api.put("/home")
def home_settings():
    from home_integration import save
    data = body()
    save(desk.text(data, "url"), desk.text(data, "token"), desk.text(data, "entities"))
    return jsonify(ok=True)


@api.post("/home")
def home_action():
    from home_integration import command
    data = body()
    entity = desk.text(data, "entity", 140)
    operation = desk.text(data, "action", 30)
    outcome = command(entity, operation)
    with database() as db:
        desk.log(db, "home", entity, operation)
    return jsonify(result=outcome)
