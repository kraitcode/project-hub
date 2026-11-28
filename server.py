#!/usr/bin/env python3
"""Project Hub — локальная панель проектов.

Сканирует рабочую папку (родитель каталога со скриптом), отдаёт её содержимое
в браузер и умеет открывать папки и запускать скрипты запуска проектов.

Только стандартная библиотека Python. Слушает исключительно 127.0.0.1.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("PROJECT_HUB_ROOT") or HERE.parent).resolve()
INDEX = HERE / "index.html"
HOST = "127.0.0.1"
PORT = int(os.environ.get("PROJECT_HUB_PORT", "8777"))

# Куда не залезаем при подсчёте размера: служебный мусор.
SKIP_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__pycache__", ".venv", "venv",
    ".idea", ".vs", ".vscode", "dist", "out", "bin", "obj", ".next", ".cache",
}

# Какие файлы вообще разрешено запускать.
RUNNABLE_EXT = {".bat", ".cmd", ".ps1", ".py", ".exe", ".js"}

# Что считаем точкой входа и показываем в карточке.
ENTRY_EXT = RUNNABLE_EXT | {".md", ".txt", ".json", ".rbxl", ".rbxlx", ".sln", ".csv", ".ps1"}

# Приоритет при сортировке точек входа в карточке.
ENTRY_PRIORITY = {
    "run.bat": 0, "start.bat": 0, "run.cmd": 0, "run.py": 1, "main.py": 1,
    "start.ps1": 2, "build.bat": 3, "build.cmd": 3, "build.ps1": 3,
}

# Признаки технологий: ищем файлы с такими именами в корне проекта.
TECH_MARKERS = [
    ("default.project.json", "Rojo"),
    ("package.json", "Node"),
    ("pyproject.toml", "Python"),
    ("requirements.txt", "Python"),
    ("CMakeLists.txt", "C++"),
    ("Cargo.toml", "Rust"),
    ("go.mod", "Go"),
    (".gitignore", "git"),
]

# Расширения, по которым тоже определяем стек.
TECH_EXT = {
    ".rbxl": "Roblox", ".rbxlx": "Roblox", ".lua": "Lua", ".luau": "Luau",
    ".py": "Python", ".js": "JS", ".ts": "TS", ".ps1": "PowerShell",
    ".cpp": "C++", ".h": "C++", ".cs": "C#", ".rs": "Rust", ".html": "Web",
}

SCAN_TTL = 20.0  # секунд, кэш сканирования

_cache: dict = {"at": 0.0, "data": None}
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Сканирование
# --------------------------------------------------------------------------- #

def human_size(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if n < 1024 or unit == "ТБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"


def walk_project(path: Path) -> dict:
    """Размер, количество файлов, время последнего изменения, свежайший файл."""
    total = 0
    files = 0
    latest = 0.0
    latest_name = ""
    stack = [path]

    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP_DIRS:
                        stack.append(Path(entry.path))
                    continue
                stat = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            files += 1
            total += stat.st_size
            if stat.st_mtime > latest:
                latest = stat.st_mtime
                latest_name = entry.name

    return {
        "size": total,
        "size_label": human_size(total),
        "files": files,
        "modified": latest or path.stat().st_mtime,
        "latest_file": latest_name,
    }


def detect_tech(path: Path, root_files: list[str], ext_counter: dict) -> list[str]:
    tech: list[str] = []

    def add(name: str) -> None:
        if name not in tech:
            tech.append(name)

    for marker, name in TECH_MARKERS:
        if marker in root_files or (path / marker).exists():
            add(name)
    for ext, name in TECH_EXT.items():
        if ext_counter.get(ext):
            add(name)
    if (path / ".git").exists():
        add("git")
    if any(n.lower().endswith((".rbxl", ".rbxlx")) for n in root_files):
        add("Roblox")
    return tech[:5]


def collect_entries(path: Path) -> list[dict]:
    items = []
    try:
        children = sorted(os.scandir(path), key=lambda e: e.name.lower())
    except OSError:
        return items

    for entry in children:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
        except OSError:
            continue
        ext = Path(entry.name).suffix.lower()
        if ext not in ENTRY_EXT:
            continue
        items.append({
            "name": entry.name,
            "ext": ext,
            "runnable": ext in RUNNABLE_EXT,
            "doc": ext in {".md", ".txt"},
            "size": entry.stat(follow_symlinks=False).st_size,
        })

    items.sort(key=lambda i: (ENTRY_PRIORITY.get(i["name"].lower(), 50), i["name"].lower()))
    return items[:14]


def scan() -> dict:
    projects = []
    seen_ext: dict[str, int] = {}

    try:
        children = sorted(os.scandir(ROOT), key=lambda e: e.name.lower())
    except OSError as exc:
        return {"root": str(ROOT), "error": f"не удалось прочитать папку: {exc}", "projects": []}

    for entry in children:
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if entry.name.startswith(".") or entry.name in SKIP_DIRS:
            continue

        path = Path(entry.path)
        if path == HERE:  # саму панель в список не показываем
            continue

        try:
            root_files = [f.name for f in os.scandir(path) if f.is_file()]
        except OSError:
            root_files = []

        try:
            info = walk_project(path)
        except OSError:
            continue

        # лёгкий подсчёт расширений (только в корне) для определения стека
        ext_counter: dict[str, int] = {}
        for name in root_files:
            ext_counter[Path(name).suffix.lower()] = ext_counter.get(Path(name).suffix.lower(), 0) + 1
        for ext, count in ext_counter.items():
            seen_ext[ext] = seen_ext.get(ext, 0) + count

        projects.append({
            "name": entry.name,
            "path": entry.name,
            **info,
            "tech": detect_tech(path, root_files, ext_counter),
            "entries": collect_entries(path),
            "has_readme": any(n.lower().startswith("readme") for n in root_files),
        })

    projects.sort(key=lambda p: p["modified"], reverse=True)

    return {
        "root": str(ROOT),
        "projects": projects,
        "count": len(projects),
        "total_size": sum(p["size"] for p in projects),
        "total_size_label": human_size(sum(p["size"] for p in projects)),
        "total_files": sum(p["files"] for p in projects),
        "scanned_at": time.time(),
        "port": PORT,
    }


def get_projects(force: bool = False) -> dict:
    with _lock:
        fresh = _cache["data"] is not None and (time.time() - _cache["at"]) < SCAN_TTL
        if fresh and not force:
            return _cache["data"]
        data = scan()
        _cache["at"] = time.time()
        _cache["data"] = data
        return data


# --------------------------------------------------------------------------- #
# Действия
# --------------------------------------------------------------------------- #

class BadRequest(Exception):
    pass


def resolve_inside(relative: str) -> Path:
    candidate = (ROOT / relative).resolve()
    if candidate != ROOT and ROOT not in candidate.parents:
        raise BadRequest("путь вне рабочей папки")
    if not candidate.exists():
        raise BadRequest("путь не найден")
    return candidate


def act(payload: dict) -> str:
    action = payload.get("action")
    target = resolve_inside(str(payload.get("path", "")))

    if action == "explorer":
        if not target.is_dir():
            raise BadRequest("это не папка")
        subprocess.Popen(["explorer", str(target)])
        return f"Открыл папку: {target.name}"

    if action == "open":
        file_name = str(payload.get("file", ""))
        if not file_name or Path(file_name).name != file_name:
            raise BadRequest("некорректное имя файла")
        file_path = target / file_name
        if not file_path.is_file():
            raise BadRequest("файл не найден")
        os.startfile(str(file_path))  # noqa: S606 — Windows-only, осознанно
        return f"Открыл файл: {file_name}"

    if action == "run":
        file_name = str(payload.get("file", ""))
        if not file_name or Path(file_name).name != file_name:
            raise BadRequest("некорректное имя файла")
        script = target / file_name
        if not script.is_file():
            raise BadRequest("файл не найден")
        ext = script.suffix.lower()
        if ext not in RUNNABLE_EXT:
            raise BadRequest(f"запускать файлы {ext} не разрешено")

        quoted = f'"{script}"'
        if ext in {".bat", ".cmd"}:
            command = f'start "" cmd /k {quoted}'
        elif ext == ".ps1":
            command = f'start "" powershell -NoExit -ExecutionPolicy Bypass -File {quoted}'
        elif ext == ".py":
            command = f'start "" "{sys.executable}" {quoted}'
        elif ext == ".js":
            command = f'start "" node {quoted}'
        else:
            command = f'start "" {quoted}'

        subprocess.Popen(command, cwd=str(target), shell=True)
        return f"Запустил: {file_name}"

    raise BadRequest("неизвестное действие")


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #

class Handler(BaseHTTPRequestHandler):
    server_version = "ProjectHub/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # тише в консоли
        pass

    def _respond(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code: int, data: dict) -> None:
        self._respond(code, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                      "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        route = urlparse(self.path).path

        if route in ("/", "/index.html"):
            try:
                self._respond(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                self._respond(500, b"index.html not found", "text/plain; charset=utf-8")
            return

        if route == "/api/projects":
            force = "refresh=1" in self.path
            self._json(200, get_projects(force=force))
            return

        if route == "/favicon.ico":
            self._respond(204, b"", "image/x-icon")
            return

        self._respond(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        if urlparse(self.path).path != "/api/action":
            self._respond(404, b"not found", "text/plain; charset=utf-8")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            message = act(payload)
            self._json(200, {"ok": True, "message": message})
        except BadRequest as exc:
            self._json(400, {"ok": False, "message": str(exc)})
        except Exception as exc:  # noqa: BLE001 — наверх отдаём текст ошибки
            self._json(500, {"ok": False, "message": f"{type(exc).__name__}: {exc}"})


def main() -> int:
    if not INDEX.exists():
        print(f"Не найден {INDEX}", file=sys.stderr)
        return 1

    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        print(f"Не удалось занять {HOST}:{PORT} — {exc}")
        print("Возможно, панель уже запущена. Открой http://127.0.0.1:%d" % PORT)
        return 1

    url = f"http://{HOST}:{PORT}/"
    print("Project Hub запущен")
    print(f"  рабочая папка: {ROOT}")
    print(f"  адрес:         {url}")
    print("  остановка:     Ctrl+C")
    if not os.environ.get("PROJECT_HUB_NO_BROWSER"):
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nОстановлено.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
