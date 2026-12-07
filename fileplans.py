"""Preview and journal same-filesystem file moves with a reversible operation."""
import ctypes
import os
import stat
from pathlib import Path

from storage import database
from workspace import FILE_LOCK, approved_path, find_record, log, set_record


def identity(path):
    metadata = path.stat(follow_symlinks=False)
    return [metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns]


def preview(source, destination, suffix):
    with FILE_LOCK, database() as db:
        folder = approved_path(db, source, directory=True)
        target = approved_path(db, destination, directory=True)
        if folder == target or not suffix.startswith(".") or not suffix[1:].isalnum():
            raise ValueError("Use duas pastas diferentes e uma extensão como .pdf.")
        plan = []
        for path in sorted(folder.iterdir()):
            if len(plan) >= 100:
                break
            if path.is_symlink() or not path.is_file() or path.suffix.casefold() != suffix.casefold():
                continue
            output = target / path.name
            conflict = os.path.lexists(output) or path.stat().st_dev != target.stat().st_dev
            plan.append({"from": str(path), "to": str(output), "identity": identity(path),
                         "status": "conflito" if conflict else "previsto"})
        if not plan:
            raise ValueError("Nenhum arquivo com essa extensão na pasta de origem.")
        return set_record(db, "move", f"Organizar {suffix}", {"files": plan, "state": "preview"})


def is_original(directory, name, expected):
    try:
        metadata = os.stat(name, dir_fd=directory, follow_symlinks=False)
        return stat.S_ISREG(metadata.st_mode) and [
            metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns
        ] == expected
    except OSError:
        return False


def rename_exclusive(source_dir, source, target_dir, target):
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    if rename(source_dir, os.fsencode(source), target_dir, os.fsencode(target), 1) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target)


def transfer(db, entry, undo):
    first, second = ("to", "from") if undo else ("from", "to")
    source = Path(entry[first])
    target = Path(entry[second])
    if approved_path(db, str(source.parent), directory=True) != source.parent:
        raise ValueError("A pasta de origem mudou.")
    if approved_path(db, str(target.parent), directory=True) != target.parent:
        raise ValueError("A pasta de destino mudou.")
    flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
    source_dir = os.open(source.parent, flags)
    try:
        target_dir = os.open(target.parent, flags)
        try:
            original = entry["identity"]
            if is_original(target_dir, target.name, original):
                try:
                    os.stat(source.name, dir_fd=source_dir, follow_symlinks=False)
                except FileNotFoundError:
                    return
            if not is_original(source_dir, source.name, original):
                raise ValueError("O arquivo mudou ou foi removido.")
            rename_exclusive(source_dir, source.name, target_dir, target.name)
            if not is_original(target_dir, target.name, original):
                rename_exclusive(target_dir, target.name, source_dir, source.name)
                raise ValueError("O arquivo foi substituído durante a operação.")
        finally:
            os.close(target_dir)
    finally:
        os.close(source_dir)


def apply(record_id, undo):
    with FILE_LOCK:
        with database() as db:
            row = find_record(db, record_id, "move")
        data = row["data"]
        state = "undoing" if undo else "applying"
        valid_states = {"applied", "undoing", "undo-partial"} if undo else {"preview", "applying", "partial"}
        if data["state"] not in valid_states:
            raise ValueError("Esse plano já foi processado ou precisa da ação anterior.")
        data["state"] = state
        selected = {"movido", "desfazendo", "erro ao desfazer"} if undo else {"previsto", "movendo", "erro ao mover"}
        for entry in data["files"]:
            if entry["status"] not in selected:
                continue
            entry["status"] = "desfazendo" if undo else "movendo"
            with database() as db:
                set_record(db, "move", row["title"], data, record_id=record_id)
            try:
                with database() as db:
                    transfer(db, entry, undo)
                entry["status"] = "desfeito" if undo else "movido"
                entry.pop("error", None)
            except (OSError, ValueError) as exc:
                entry["status"] = "erro ao desfazer" if undo else "erro ao mover"
                entry["error"] = str(exc)
            with database() as db:
                set_record(db, "move", row["title"], data, record_id=record_id)
        failures = any(entry["status"] in {"erro ao desfazer", "movido", "desfazendo"} for entry in data["files"])
        if undo:
            data["state"] = "undo-partial" if failures else "undone"
        else:
            data["state"] = "partial" if any(entry["status"] == "erro ao mover" for entry in data["files"]) else "applied"
        with database() as db:
            set_record(db, "move", row["title"], data, record_id=record_id)
            count = sum(entry["status"] == ("desfeito" if undo else "movido") for entry in data["files"])
            log(db, "move", row["title"], f"{count} {'desfeitos' if undo else 'movidos'}.")
        return data
