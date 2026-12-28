# AI Video Studio

Local web app (WSL 2) in which the user supervises Claude Code while it makes videos. It is not a video editor. Users write instructions and rules; Claude Code works in a project folder; the app queues, isolates, watches, versions and plays. Read `docs/ARCHITECTURE.md` before changing the runner, the sandbox or the library, and `README.md` and `docs/GUIDE.md` for user-facing behaviour.

## Commands

```bash
python3 start.py                                   # install, build if sources changed, run on port 8780
cd app/backend
../../.venv/bin/python -m pytest -n 8              # real server and sandbox, stand-in for Claude; about 30 s
../../.venv/bin/ruff check . ../agent_tools && ../../.venv/bin/ruff format . ../agent_tools
cd ../frontend
npx tsc --noEmit && npx eslint && npm run build    # browser tests use the built out/
npx playwright test
```

`AVS_LIVE=1 … pytest -k real_claude` uses the user's Claude quota. `-k windows_blender` starts Blender on Windows. The first install of test tools: `.venv/bin/pip install -e 'app/backend[dev]'`.

## Map

- `app/backend/avs/`: FastAPI, SQLAlchemy, SQLite. `studio.py` wires the services, `runner.py` runs tasks, `turns.py` lets automatically approved programs start one at a time, `load.py` measures CPU, GPU and RAM, `chat.py` answers in the read-only project chat, `plans.py` decides the next step of a plan, `heavy.py` warns about heavy CPU and GPU use, `global_library.py` serves the shared material, `library.py` tracks files, `exporter.py` copies finished videos, `storage.py` cleans up and moves projects, `adapters/` holds one file per external tool.
- `app/agent_tools/`: runs inside the sandbox, standard library only: launcher, permission hook, `studio` command.
- `app/frontend/`: Next.js static export, Tailwind, SWR refreshed by server events (`lib/hooks.ts`). Pages use query parameters: `/project?id=1&tab=videos`.

## Never

- Edit or delete user data: `projects/`, `global_rules/`, `global_library/`, `database/`, `task_data/`, `config/`, `output/`, `.env`, or the output folder named in `.env`. Tests use their own temporary data.
- Overwrite or remove finished videos, or copies in the output folder.
- Stop a running server without asking. It may be in the middle of a task. The user restarts it to load changes.
- Show the access key, tokens or Claude credentials in logs, API answers or the dashboard. Pass new log text through `redact`.
- Open the database of AI Voice Studio. Use its documented REST API or its `voice` command.

## Rules for code

- Never open a database write while holding the runner's lock, and do no slow work inside a write.
- A project folder is `project_root()`, never `projects/<dir_name>`: it may be on another drive. Anything that changes project files calls `storage.require_workspace()` first.
- Every path from outside goes through `inside()` in `paths.py`. Windows paths go through `linux_path()` and `windows_path()`.
- Use only Claude Code options that `claude --help` lists, and add new ones to the check in `claude_cli.py`.
- A program that a task starts outside the sandbox (as Blender on Windows) needs an approval that shows exactly what will run.
- A task never changes a rule. It proposes exact replacements, and only the user's click saves them (`Studio.approve_rules`).
- The project chat must stay unable to write, run commands or start tasks. Only the user sends instructions.
- A new production only plans. Its steps start when the user says so, never by themselves.
- A setting that gives tasks more freedom must ask for confirmation in `save_preferences`.
- Schema change: edit `models.py` and add a migration in `app/backend/migrations/versions`.
- No invented status, progress or sample data. Show what is known.
- Errors for users are `StudioError` with a plain message and, if possible, a hint about what to do.
- In the dashboard, colour only signals state: blue active, green done, amber needs the user, red failed.
- When behaviour changes, update `README.md`, `docs/GUIDE.md`, `.env.example` and the tests in the same change.
