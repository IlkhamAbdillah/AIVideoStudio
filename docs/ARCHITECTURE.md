# Architecture

One Python process serves the API, live events and the dashboard, and starts one Claude Code process per task.

```
Browser ── HTTP + Server-Sent Events ── FastAPI (app/backend/avs)
                                          ├─ SQLite: projects, tasks, versions, activity
                                          ├─ library + watcher: project folders → database
                                          ├─ adapters: AI Voice Studio, Fish Audio, FFmpeg, Blender, …
                                          └─ runner ─ sandbox ─ claude --print
                                                                  ├─ permission hook → app
                                                                  └─ Bash → stricter sandbox → `studio` command → app
```

## Modules

| Module (`app/backend/avs/`) | Task |
| --- | --- |
| `runner.py` | Queue, locks, processes, live status, cancel, retry, recovery after a crash |
| `turns.py` | With automatic approval, decides which program may start next |
| `load.py` | CPU, GPU and RAM use, from Windows under WSL |
| `plans.py` | The plan of a new production, and which step comes next |
| `global_library.py` | The folder with material for all projects |
| `heavy.py` | Tells when a task uses the processor or graphics card heavily |
| `chat.py` | Conversations about a project, and the global chat: read-only, outside the queue |
| `claude_cli.py` | The only place that knows Claude Code's options and output |
| `context.py` | What Claude receives: rules in the system prompt, the request as the prompt |
| `validation.py` | Checks results without relying on Claude's word |
| `sandbox.py`, `policy.py` | Kernel limits, and the allow, refuse or ask decision for each tool call |
| `library.py`, `watcher.py` | Assets, versions and videos from the files on disk |
| `exporter.py` | Copies finished videos to the output folder, in its own thread |
| `storage.py` | Sizes, clean-up, moving a project to another drive and back |
| `rules.py` | Rule files, their versions and precedence |
| `studio.py`, `api.py`, `agent_api.py` | Operations, dashboard API, API for running tasks |
| `adapters/` | One file per external service, with one common interface |

`app/agent_tools/` runs inside the sandbox: launcher, permission hook and the `studio` command. `app/frontend/` is a static Next.js export; the page for a project is `/project?id=1&tab=videos`.

## Decisions

- **The disk is the truth for files.** The database holds facts about them. Notifications give speed; a regular comparison gives certainty.
- **Status comes from events.** "Rendering", for example, means that a render command is running. There are no percentages, because Claude Code does not report any.
- **A task succeeds only if** Claude Code exits cleanly, returns the structured result, and final videos pass ffprobe checks for size, frame rate and codec.
- **Locks.** A task for one format "only" locks that format; every other task locks the project. A production always gets the whole project, because it writes scripts and sound in the shared folders. Tasks of different projects run in parallel up to the limit.
- **Rules are read-only for tasks.** Each task records the rule versions it used. A conflict carries exact replacements for the rule file; the user's click saves them and queues the task again in one write. The text comes from the stored result, not from the browser, and nothing is saved unless every replacement fits exactly once.
- **An answer belongs to the task that asked.** It is added to `tasks.answers` together with the question, and the same task is queued again. So one request stays one task, one plan step and one revision. Only a message after another end (`Studio._follow_up`) makes a new task. Older databases hold answers as tasks of their own. `chains.py` finds such a chain; `Studio.task` returns its newest task, and `views.task` shows it as one. `Revision.number` names the file on the disk and never changes, while the number users see leaves the answers out.
- **The time limit measures Claude, not its programs.** While a shell command runs, neither the time limit nor the silence limit counts. Each command has its own limit (`command_timeout_minutes`), which Claude Code enforces.
- **A continued attempt keeps the temporary folder** of the one before, because its session knows those files by their full path. A new task gets an empty one.
- **`--restricted` confines the file tools to the project,** so the temporary folder, the global library and the folders from Settings are named with `--add-dir`. The hook and the kernel still refuse to write in the shared ones.
- **A key of an outside service stays in the app.** It is a file in `config/`, which the sandbox hides. A task asks through the `studio` command, and the app calls the service. `redact` knows the key itself, not only its form, and no route returns it.
- **Final videos are never overwritten.** Each is hard-linked into `.versions/videos` and write-protected.
- **The output folder holds copies.** Work happens on the Linux drive, because hard links, change notifications and kernel limits work reliably there.
- **Windows Blender is started by the app,** not by the task, with a private copy of the script the user approved. It is stopped through its Windows process number.
- **Tasks share a fixed set of processor cores.** The limit is a CPU affinity on the Claude process, which every program it starts inherits; Blender outside the sandbox gets a thread count. A program could widen its own affinity, so this protects comfort, not security.
- **The chat only suggests rules.** A code block names the rule file, and the user's click saves it through the normal rules API.
- **Automatic approval is a queue.** A request is approved when its turn comes. A command holds its turn until Claude Code reports its result, a Blender run until Blender ends. A Blender run does not wait for a command of its own task, because that command may have started it.
- **A Blender run ends with the command that asked for it,** so a command that reached its time limit leaves no render behind.
- **A stored project is frozen.** On a Windows drive there are no reliable permissions, times or notifications, so it is only read there. A move copies, reads back, compares, renames, updates the database and then deletes the original. A journal in `task_data/moves` lets the next start finish or undo an interrupted move.
- **A new production is planned by a task of its own.** It has reading tools only and a sandbox without a writable project folder. Its result holds the steps. Each step is a normal task that continues the Claude session of the one before and gets the whole plan in its prompt.
- **Only the next step of a plan is ever queued.** It is created in the same write that completes the step before (`Studio._continue_plan`), so a failure, question or cancellation needs no clean-up, and a restart loses nothing.
- **A plan ends when its steps are done, or when it is closed.** `plan_closed_at` only hides it and stops the series. The user closes a plan, or `Studio.create_task` does when the user stopped it before (`plans.stopped`: `plan_until` is empty although a step was started). A plan that only waits between two steps keeps `plan_until` and stays open.
- **The global library has no database records.** It is read from the disk each time. Tasks and chats get its path and file list in the system prompt, and read access from the sandbox. Tools outside the sandbox accept project files only, so Claude copies what it needs into the project. Tasks cannot write there: the app itself copies new music and effects after a task, judged by their content, before the next step of a plan can start.
- **Heavy work is measured per task for the processor,** from the time used by the process tree of the task. The graphics card has no such numbers under WSL, so the app reports the runs of Blender, which it starts itself.
- **Only one MCP server can reach a task.** Normally `--strict-mcp-config` skips them all. If the user turned on the Fish Audio connection, that option is left out, and `allowedMcpServers` in the task's settings lets in only the address of Fish Audio. The permission list names six of its tools, and the hook checks each call again. `adapters/connector.py` finds the server with `claude mcp list`. The app never sees the sign-in. `studio voice save` downloads the result, only from Fish Audio.
- **A chat is not a task.** It gets only reading tools, its own hook route with its own token, and a sandbox without a writable project folder. It takes no lock. Moving, cleaning and deleting a project wait until its answer has ended.
- **The global chat is a chat without a project** (`project_id` is NULL). It runs in the folder of the global rules, which is read-only for it, and gets the list of projects in its prompt instead of their files.
- **Tokens come from the event that ends an answer.** A stopped answer has none, and nothing is estimated. Claude Code reports the tokens of one run but the cost of the whole session, so `chats.session_cost` keeps the last total and an answer costs the difference.
- **Clean-up needs the digest of the list the user saw,** so files that appeared later are not deleted.
- **Lock order.** Code may take the runner's lock inside a database write, so never open a database write while holding the runner's lock.

## Implementation plan

All phases are built.

1. Foundation: configuration, database, migrations, access protection
2. Projects, formats, rule files and versions
3. Claude Execution Manager: sandbox, hook, stream parsing, queue, recovery
4. Library: watcher, assets, versions, videos, streaming
5. Integrations and the `studio` command
6. Dashboard with live updates
7. Tests: backend, browser, live Claude; documentation

## Risks and limits

- **Network is not isolated.** Landlock version 1 controls files only. With web access off, web tools and download commands are refused, but a script could still open a connection.
- **The command policy reads text and can be fooled,** for example by a script that deletes files. The kernel limits still apply: such a script cannot leave its project.
- **Blender on Windows is outside the isolation.** The user approves the script text, but the script can load other files, such as the `.blend` file or a Python file of the project, that are not shown.
- **Automatic approval removes the user from that check.** It is off by default and must be confirmed.
- **Files a task may write can be damaged by it.** Copies are kept of files up to the limit in Settings (10 MB). A larger file that is rewritten in place loses its earlier content. Landlock version 1 also does not cover `truncate`, so it cannot stop a file outside the project from being emptied by a program that calls it directly.
- **Claude Code needs its own sign-in,** so its process can read its configuration folder. Shell commands started by it cannot.
- **Claude Code changes.** At start the app checks that every option it uses exists, and Diagnostics reports missing ones.
- **Consistency is judged by Claude.** The app verifies technical facts, not whether a character looks the same.
- **Usage limits.** Tasks spend the quota of your Claude account.
- **One user.** There are no accounts or roles.
