# Project Hub

A local dashboard for every project in a folder. Opens in your browser, shows sizes, last-modified
dates, detected stack, and one-click launch buttons. Zero dependencies: Python standard library
only (3.9+).

**Русская версия:** [README.ru.md](README.ru.md)

## Run

Double-click `start.bat`, or:

```
py server.py
```

The browser opens at `http://127.0.0.1:8777/`. Another port:

```
set PROJECT_HUB_PORT=9000
py server.py
```

Point it at a different folder with `PROJECT_HUB_ROOT` (defaults to the parent directory of the
script).

## Features

- Scans the working folder: every subdirectory becomes a project card.
- Size, file count, last change, and the most recently touched file.
- Stack detection: Roblox / Rojo / Python / Node / C++ / PowerShell / git.
- **📂 Folder** — opens the project in Explorer.
- **▶ filename** — runs the entry point in a separate window (`run.bat`, `build.cmd`, `*.ps1`,
  `*.py`, `*.js`, `*.exe`).
- **📄 filename** — opens a file in its default app (README, `.rbxl`, JSON, …).
- Search by name, stack, and files; sort by freshness / name / size / file count.
- Auto-refresh every 30 seconds.

## Security model

- The server binds to `127.0.0.1` only — unreachable from the local network.
- Every action verifies the path is inside the working folder.
- Only whitelisted extensions can be launched, and only from the project root.
- Scan results are cached for 20 seconds; the **Refresh** button resets the cache (`?refresh=1`).
- Service folders (`.git`, `node_modules`, `build`, `dist`, …) are skipped when computing size.

## Files

- `server.py` — HTTP server, scanner, and actions (stdlib only).
- `index.html` — UI (plain JS, no build step).
- `start.bat` — one-click launch.

## License

MIT — see [LICENSE](LICENSE).
