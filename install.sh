#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
root=$(pwd -P)
umask 077
mkdir -p .runtime/models
for command in python3 curl sha256sum ffmpeg espeak-ng notify-send xdg-open systemctl; do
  command -v "$command" >/dev/null || { echo "Dependência do sistema ausente: $command" >&2; exit 1; }
done

/usr/bin/python3 - <<'PYGTK'
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("WebKit", "6.0")
from gi.repository import Gtk, WebKit
PYGTK

[[ -x .venv/bin/python ]] || python3 -m venv .venv
CMAKE_BUILD_PARALLEL_LEVEL=4 CMAKE_ARGS="-DGGML_NATIVE=OFF" .venv/bin/pip install -r requirements.txt
install_model() {
  local path=$1 digest=$2 url=$3
  if [[ ! -f "$path" ]] || ! printf '%s  %s\n' "$digest" "$path" | sha256sum --status -c; then
    curl -fL --retry 2 "$url" -o "$path.part" || return
    printf '%s  %s\n' "$digest" "$path.part" | sha256sum -c || return
    mv -- "$path.part" "$path"
  fi
}

chat_digest=183715c435899236895da3869489cc30ac241476b4971a20285b1a462818a5b4
install_model .runtime/models/teraps.gguf "$chat_digest" \
  "https://registry.ollama.ai/v2/library/qwen2.5/blobs/sha256:$chat_digest"
install_model .runtime/models/ggml-base.bin 60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe \
  https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin
install_piper() {
  local voice=pt_BR-faber-medium base=https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium
  if [[ ! -x .runtime/piper/bin/piper ]]; then
    .venv/bin/python -m pip install uv==0.13.13 || return
    export UV_PYTHON_INSTALL_DIR="$root/.runtime/python"
    .venv/bin/uv python install 3.13.18 || return
    [[ -x .runtime/piper/bin/python ]] || .venv/bin/uv venv --python 3.13.18 .runtime/piper || return
    .venv/bin/uv pip install --python .runtime/piper/bin/python piper-tts==1.9.0 || return
  fi
  install_model ".runtime/models/$voice.onnx" 75e913eb463db0b6ac7ddf68d3e4c9ac19ace36dc3b710a81039b448352b8ffc \
    "$base/$voice.onnx" || return
  install_model ".runtime/models/$voice.onnx.json" 6b6801319e5a70aa4d75c63343515f55d1cd671ecd1ac511586bc16216812261 \
    "$base/$voice.onnx.json"
}
install_piper || echo 'Voz neural indisponível. A síntese usará eSpeak NG.' >&2

units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
mkdir -p -- "$units" "$apps"
.venv/bin/python - "$root" "$units" "$apps" <<'PY'
import sys
from pathlib import Path

root, units, apps = map(Path, sys.argv[1:])
systemd = str(root).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
(units / "teraps.service").write_text(f"""[Unit]
Description=Teraps personal assistant
PartOf=graphical-session.target
After=graphical-session-pre.target

[Service]
ExecStart="{systemd}/.venv/bin/python" "{systemd}/server.py"
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
""")
def desktop_argument(path):
    result = str(path).replace("\\", "\\\\\\").replace("%", "%%")
    for character in ('"', '$', '`'):
        result = result.replace(character, "\\\\" + character)
    return '"' + result + '"'

entry = f"""[Desktop Entry]
Type=Application
Name=Teraps
Comment=Assistente pessoal
Exec=/usr/bin/python3 {desktop_argument(root / 'native.py')}
Icon=org.teraps.Teraps
StartupNotify=true
StartupWMClass=org.teraps.Teraps
Terminal=false
Categories=Utility;
"""
(apps / "org.teraps.Teraps.desktop").write_text(entry)
(apps / "teraps.desktop").write_text(entry + "NoDisplay=true\n")

(apps / "teraps-ditado.desktop").write_text(f"""[Desktop Entry]
Type=Application
Name=Teraps — ditado
Comment=Iniciar ou encerrar o ditado pelo microfone padrão
Exec={desktop_argument(root / '.venv/bin/python')} {desktop_argument(root / 'desktop.py')}
Icon=audio-input-microphone
Terminal=false
NoDisplay=true
""")
PY
chmod 644 "$apps/teraps.desktop" "$apps/org.teraps.Teraps.desktop" "$apps/teraps-ditado.desktop"
icons=${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/128x128/apps
mkdir -p -- "$icons"
install -m 644 static/teraps.png "$icons/org.teraps.Teraps.png"
if command -v kbuildsycoca6 >/dev/null && command -v busctl >/dev/null; then
  kbuildsycoca6 --noincremental || true
  .venv/bin/python desktop.py register || echo 'O atalho pode ser configurado nos ajustes do KDE.' >&2
fi
systemctl --user daemon-reload
systemctl --user enable teraps.service
systemctl --user restart teraps.service
for attempt in {1..20}; do
  if curl -fsS --unix-socket "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/teraps/service.sock" -H 'X-Teraps: local' http://teraps.local/api/state >/dev/null 2>&1; then
    echo 'Teraps disponível como aplicativo no menu do KDE.'
    exit 0
  fi
  sleep 1
done
journalctl --user -u teraps.service -n 25 --no-pager
exit 1
