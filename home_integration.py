"""Optional user-configured Home Assistant connection."""
import json
import os
import re
import tempfile
from urllib.parse import urlsplit

import requests

from storage import DATA

CONFIG = DATA / "home-assistant.json"
ENTITY = re.compile(r"(?:light|switch|fan|input_boolean)\.[a-z0-9_]+")


def configuration():
    if not CONFIG.is_file():
        return {"url": "", "token": "", "entities": []}
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def save(url, token, entities):
    settings = configuration()
    if not url:
        CONFIG.unlink(missing_ok=True)
        return
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password
            or parts.query or parts.fragment):
        raise ValueError("Informe o endereço base do Home Assistant.")
    names = list(dict.fromkeys(line.strip() for line in entities.splitlines() if line.strip()))
    if len(names) > 25 or any(not ENTITY.fullmatch(name) for name in names):
        raise ValueError("Informe até 25 entidades light, switch, fan ou input_boolean.")
    if not token and url.rstrip("/") == settings["url"]:
        token = settings["token"]
    if not token or not names or "\n" in token or "\r" in token:
        raise ValueError("Informe o token e as entidades autorizadas.")
    fd, name = tempfile.mkstemp(prefix="home-assistant-", dir=DATA)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as target:
            json.dump({"url": url.rstrip("/"), "token": token, "entities": names}, target)
        os.replace(name, CONFIG)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def command(entity, action="state"):
    settings = configuration()
    if entity not in settings["entities"] or not ENTITY.fullmatch(entity):
        raise ValueError("Habilite essa entidade em Casa inteligente.")
    headers = {"Authorization": "Bearer " + settings["token"]}
    if action not in {"state", "turn_on", "turn_off"}:
        raise ValueError("Ação residencial inválida.")
    try:
        if action == "state":
            response = requests.get(settings["url"] + "/api/states/" + entity, headers=headers,
                                    timeout=5, allow_redirects=False)
        else:
            domain = entity.split(".", 1)[0]
            response = requests.post(settings["url"] + f"/api/services/{domain}/{action}", headers=headers,
                                     json={"entity_id": entity}, timeout=5, allow_redirects=False)
        if response.status_code != 200:
            raise ValueError(f"Home Assistant respondeu HTTP {response.status_code}.")
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise ValueError("Não foi possível consultar o Home Assistant. Verifique o endereço e o token.") from exc
    if action == "state":
        return {"name": data.get("attributes", {}).get("friendly_name", entity), "state": data.get("state", "")}
    return {"name": entity, "state": "Solicitado"}
