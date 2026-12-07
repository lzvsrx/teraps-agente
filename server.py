import logging
import os
import sqlite3
import subprocess
import tempfile
import threading
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request
from waitress import serve

import assistant
import desktop
import workspace
from deskapi import api as desktop_api
from storage import database, initialize, items, messages, save_turn
from localrpc import HOST, ORIGIN, socket_path

app = Flask(__name__, static_folder="static")
app.register_blueprint(desktop_api)
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
chat_lock = threading.Lock()


@app.before_request
def protect_local_api():
    if request.host != HOST:
        abort(403)
    if request.path.startswith("/api/"):
        if request.headers.get("X-Teraps") != "local":
            abort(403)
        if request.headers.get("Origin") not in (None, ORIGIN):
            abort(403)


@app.after_request
def response_headers(response):
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; media-src 'self' blob:; object-src 'none'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def home():
    return app.send_static_file("index.html")


@app.get("/api/state")
def state():
    return jsonify(messages=messages(), items=items(), ai=assistant.MODEL_PATH.is_file(),
                   microphone=assistant.VOICE_PATH.is_file())


@app.post("/api/chat")
def chat():
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("text"), str):
        return jsonify(error="Envie uma mensagem de texto."), 400
    text = data["text"].strip()
    if not 1 <= len(text) <= 2500:
        return jsonify(error="A mensagem precisa ter entre 1 e 2.500 caracteres."), 400
    if not chat_lock.acquire(blocking=False):
        return jsonify(error="O Teraps já está respondendo a outra mensagem."), 409
    try:
        with database() as db:
            answer, sources = assistant.respond(text, data.get("web") is True, db, data.get("read") is True)
            save_turn(db, text, answer, sources)
        return jsonify(content=answer, sources=sources, items=items())
    finally:
        chat_lock.release()


@app.post("/api/transcribe")
def transcribe():
    if not assistant.VOICE_PATH.is_file():
        return jsonify(error="O modelo de voz ainda está sendo instalado."), 503
    audio = request.get_data()
    if not audio:
        return jsonify(error="Gravação vazia."), 400
    try:
        return jsonify(text=assistant.transcribe(audio))
    except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
        app.logger.exception("Falha na transcrição da gravação")
        return jsonify(error="Não consegui processar essa gravação."), 422


@app.post("/api/speak")
def speak():
    data = request.get_json(silent=True)
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str) or not 1 <= len(text) <= 4000:
        return jsonify(error="O texto da fala precisa ter entre 1 e 4.000 caracteres."), 400
    try:
        with tempfile.TemporaryDirectory(prefix="teraps-voice-") as folder:
            output = Path(folder) / "response.wav"
            if not desktop.piper_audio(text, output):
                subprocess.run(
                    ["espeak-ng", "-v", "pt-br", "-s", "165", "-w", str(output), "--stdin"],
                    input=text.encode(), capture_output=True, timeout=10, check=True,
                )
            wav = output.read_bytes()
    except (OSError, subprocess.SubprocessError):
        return jsonify(error="A síntese de voz do sistema está indisponível."), 503
    return Response(wav, mimetype="audio/wav")


@app.delete("/api/items/<int:item_id>")
def delete_item(item_id):
    with database() as db:
        db.execute("DELETE FROM items WHERE id=?", (item_id,))
    return jsonify(items=items())


@app.errorhandler(413)
def oversized(_):
    return jsonify(error="A gravação ou mensagem excedeu o tamanho permitido."), 413


@app.errorhandler(sqlite3.Error)
def database_error(error):
    app.logger.error("Erro no banco de dados", exc_info=error)
    return jsonify(error="O banco local está temporariamente indisponível."), 503


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    os.umask(0o077)
    initialize()
    threading.Thread(target=workspace.scheduler, daemon=True).start()
    threading.Thread(target=workspace.folder_events, daemon=True).start()
    endpoint = socket_path()
    endpoint.parent.mkdir(mode=0o700, exist_ok=True)
    serve(app, unix_socket=str(endpoint), unix_socket_perms="600", threads=6,
          max_request_body_size=7 * 1024 * 1024)
