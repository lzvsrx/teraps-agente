"""KDE shortcut registration and on-demand capture from the system microphone."""
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from localrpc import call

import workspace
from storage import DATA, ROOT, database

LOG = logging.getLogger(__name__)
VOICE_MODEL = ROOT / ".runtime/models/pt_BR-faber-medium.onnx"
PIPER = ROOT / ".runtime/piper/bin/piper"
_lock = threading.Lock()
_capture = None


def microphone():
    try:
        output = subprocess.check_output(["pactl", "get-default-source"], timeout=2, text=True)
        return output.strip() or "Microfone padrão"
    except (OSError, subprocess.SubprocessError):
        return "Microfone padrão"


def recording_active():
    with _lock:
        return _capture is not None and _capture.poll() is None


def piper_audio(text, output):
    if not (PIPER.is_file() and VOICE_MODEL.is_file()):
        return False
    try:
        subprocess.run([str(PIPER), "-m", str(VOICE_MODEL), "-f", str(output)],
                       input=text.encode(), capture_output=True, timeout=25, check=True)
    except (OSError, subprocess.SubprocessError):
        LOG.exception("Piper indisponível")
        return False
    return output.is_file()


def finish_capture(process, path):
    import assistant

    global _capture
    try:
        process.wait(timeout=52)
        result = assistant.transcribe(path.read_bytes())
        if not result:
            workspace.notify("Teraps", "Não identifiquei fala na gravação.")
            return
        with database() as db:
            workspace.set_pref(db, "draft", result)
        subprocess.Popen(["/usr/bin/python3", str(ROOT / "native.py"), "--dictation"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        LOG.exception("Falha na captura pelo atalho")
        try:
            workspace.notify("Teraps", "A gravação falhou. Verifique o microfone padrão.")
        except (OSError, subprocess.SubprocessError):
            pass
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        path.unlink(missing_ok=True)
        with _lock:
            _capture = None


def toggle_capture():
    global _capture
    with _lock:
        if _capture is not None:
            if _capture.poll() is None:
                try:
                    _capture.stdin.write(b"q\n")
                    _capture.stdin.flush()
                except BrokenPipeError:
                    pass
            return {"recording": False, "summary": "Preparando a transcrição."}
        fd, name = tempfile.mkstemp(prefix="teraps-mic-", suffix=".wav", dir=DATA)
        os.close(fd)
        path = Path(name)
        try:
            _capture = subprocess.Popen(
                ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-f", "pulse", "-i", "default",
                 "-t", "45", "-ar", "16000", "-ac", "1", str(path)],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            path.unlink(missing_ok=True)
            raise
        threading.Thread(target=finish_capture, args=(_capture, path), daemon=True).start()
    try:
        workspace.notify("Teraps · Microfone ativo", "Use o mesmo atalho para encerrar a gravação.")
    except (OSError, subprocess.SubprocessError):
        LOG.info("Notificação do microfone indisponível")
    return {"recording": True, "summary": "Gravando pelo microfone padrão."}


def register():
    service = ["busctl", "--user", "call", "org.kde.kglobalaccel", "/kglobalaccel", "org.kde.KGlobalAccel"]
    action = ["4", "teraps-ditado.desktop", "_launch", "Teraps — ditado", "Alternar ditado"]
    existing = subprocess.check_output([*service, "shortcutKeys", "as", *action], text=True).strip()
    if existing.startswith("a(ai) ") and int(existing.split()[1]):
        return
    key = str(0x10000000 | 0x02000000 | ord("Y"))
    available = subprocess.check_output(
        [*service, "globalShortcutAvailable", "(ai)s", "1", key, "teraps-ditado.desktop"], text=True
    ).strip()
    if available != "b true":
        raise RuntimeError("O atalho Meta+Shift+Y já está em uso.")
    subprocess.run([*service, "doRegister", "as", *action], check=True)
    result = subprocess.check_output(
        [*service, "setShortcutKeys", "asa(ai)u", *action, "1", "1", key, "2"], text=True
    ).strip()
    if key not in result.split():
        raise RuntimeError("O KDE não confirmou o atalho Meta+Shift+Y.")
    print("Atalho de ditado registrado no KDE: Meta+Shift+Y")


if __name__ == "__main__":
    if sys.argv[1:] == ["register"]:
        register()
    else:
        code, _, _, payload = call("POST", "/api/desk/dictate", b"{}", "application/json")
        if code != 200:
            raise SystemExit("O serviço local não conseguiu iniciar o ditado.")
        print(json.loads(payload)["summary"])
