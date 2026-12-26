# AI Video Studio

A local workspace for videos made by Claude Code. You create projects, write rules and give instructions. Claude Code researches, writes, draws, animates and renders inside the project folder. The app runs and watches it, records every file and version, and plays the finished videos.

It is not a video editor. To change something, you send a revision instruction.

## Requirements

- Linux, or Windows with WSL 2. File isolation uses Landlock (kernel 5.13 or newer).
- Python 3.12 or newer, with `venv`
- Node.js 20.9 or newer (builds the dashboard)
- FFmpeg with ffprobe: `sudo apt install ffmpeg`
- [Claude Code](https://code.claude.com/docs), signed in: run `claude`, then `/login`

Optional: AI Voice Studio for narration, sound effects and music; ComfyUI for local images; Blender (on Linux or Windows), Manim or ImageMagick.

## Start

```bash
python3 start.py
```

The first run installs packages and builds the dashboard. The terminal then prints a sign-in link:

```
First visit in a browser:  http://127.0.0.1:8780/open?key=…
```

Open it once per browser. Later, use <http://127.0.0.1:8780>. Stop with Ctrl+C. Running tasks are stopped too, and you can continue them later.

## Use

1. **Projects > New project.** Choose long-form (16:9), short-form (9:16) or both, with resolution, frame rate and length.
2. **Global rules**, and **Rules** in the project. The files contain starting text; replace it with your own. Precedence: global rules, project rules, scene instructions.
3. **Assets > references** in the project. Add pictures and documents of characters, places and style.
4. **Instructions.** Describe the work and send it. You go to the task page with the live log.
5. **Videos.** Watch the versions of each format. Long-form and short-form have separate versions and states.
6. For changes, send a revision under **Instructions**. Earlier versions stay available.

A task can stop and ask you:

- **Claude asks for your permission:** shown on every page, for example before files are deleted.
- **Needs your decision:** the request conflicts with a rule, or Claude has a question. Claude does not change rules. Edit the rule or say what to do instead, then answer on the task page.

After a failure or cancellation, **Continue** resumes the same Claude session. **Start over** begins a new one with the files as they are.

Tasks use your Claude account. In **Settings** you can choose the model and effort, and limit cost, time and the number of parallel tasks.

## Configuration

- **In the app:** Settings and Integrations.
- **At start:** copy `.env.example` to `.env`.
- **Your own command line tools:** copy `config/tools.example.json` to `config/tools.json` and edit it. Tasks are told about a tool when its `check` command succeeds.

### AI Voice Studio

The app uses its REST API if it is running, otherwise its `voice` command. It never opens its database. With both apps side by side (`../ttsStudio`), no setup is needed. Otherwise set `AVS_VOICE_URL`, `AVS_VOICE_TOKEN_FILE` and `AVS_VOICE_CLI`.

### ComfyUI

Start ComfyUI and enter its address under Integrations. Tasks send workflows in ComfyUI's API format. Which models exist depends on your installation, so describe your preferred workflow in the visual guidelines.

### Output folder

Every finished video is also copied to the output folder, as `<project>/Long-form/…` or `<project>/Short-form/…`. Choose the folder under **Settings > Output folder**, by path (`C:\Users\me\Videos`) or with Browse. The default comes from `AVS_OUTPUT_DIR` in `.env`, otherwise it is `output/` here.

- Copies are never replaced or deleted. If you delete one, it is not made again.
- After a change of folder, new videos go to the new one. Existing copies stay where they are.
- Drafts and working files stay in the project folder. That folder should stay on the Linux drive: Windows drives are slow from WSL, above all with many small files, and send no change notifications.

### Storage

The **Storage** page shows the space that is really left, and the size of each project.

- **Clean up** deletes draft videos, animation frames, packages and caches, temporary files, or earlier versions of files. You choose the groups and see the folders first. This cannot be undone. Finished videos, references, scripts and assets in use are never offered.
- **Move to drive** puts a whole project in `Project files` inside the output folder. This needs an output folder on another drive, for example `C:`. You can still watch and open everything, but Claude can only work on it after **Move back**. The original is removed after the copy was read back and compared.

#### Shrink the Linux disk

Under WSL, the Linux disk is one file on Windows (`ext4.vhdx`). It grows by itself but does not shrink when you delete files. To return the space to Windows:

1. Make a backup of anything important. Close AI Video Studio and other Linux programs, and quit Docker Desktop.
2. In Linux: `sudo fstrim /`
3. In a Windows terminal **as administrator**: `wsl --shutdown`, then `diskpart`, and in it:

```
select vdisk file="C:\Users\<you>\AppData\Local\wsl\{…}\ext4.vhdx"
attach vdisk readonly
compact vdisk
detach vdisk
exit
```

The Storage page names your file when you point at the size of the Linux disk.

### Blender on Windows

A Blender in `C:\Program Files\Blender Foundation` is found by itself; the newest version is used. For another place, set `AVS_BLENDER_BIN` in `.env`. The app starts Blender in the background for a task.

Windows programs are not covered by the isolation, so a Blender script can reach all your files. Therefore you see each new script and allow it once per task. You can turn the question off in Settings.

## Where things are

| Folder | Content |
| --- | --- |
| `projects/project-NNN-name/` | everything of one project |
| `├ references/` | your characters, environments and style |
| `├ scripts/`, `assets/`, `work/` | scripts, shared assets, working files |
| `├ long_form/`, `shorts/` | `scenes`, `renders` (drafts), `final_video` |
| `├ logs/` | execution logs of its tasks |
| `└ .versions/` | kept earlier versions |
| `global_rules/` | rules for all projects |
| `database/` | SQLite database, and daily backups in `backups/` |
| `task_data/` | server log, task context, thumbnails |
| `config/` | access key, `tools.json` |

You may add or change project files yourself; the app notices. Deleting a project moves its folder to `projects/.trash` (for a stored project, to `.trash` beside it). Nothing empties that folder.

**Backup:** the daily backup covers the database only. To save everything, stop the app and copy these folders. **Restore:** stop the app, copy a file from `database/backups/` over `database/studio.db`, delete `studio.db-wal` and `studio.db-shm`, and start.

## Security

- The server accepts only this computer and asks for the access key.
- The kernel limits each task: it can write in its own project only, and cannot read other projects, your home folder, or the app's keys and database.
- Deleting files, installing software and running scripts in Blender for Windows need your permission by default. Administrator commands, remote logins, containers and service control are refused.

Known limits are listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#risks-and-limits).

## Troubleshooting

Start with **Settings > Diagnostics**.

| Problem | Solution |
| --- | --- |
| Claude Code not found | Install it, or set `AVS_CLAUDE_BIN`. Then choose Check again. |
| Claude Code not signed in | Run `claude` in a terminal, then `/login`. |
| Task isolation fails | The kernel lacks Landlock. Under WSL, run `wsl --update` in Windows. |
| Address already in use | Set another `AVS_PORT` in `.env`. |
| No copy in the output folder | See Output folder in Diagnostics. The app tries again every minute. |
| The access key is lost | It is in `config/access_key`. Delete the file and restart for a new key. |
| A task stopped after silence | A render was longer than the limit. Raise "Stop after silence" in Settings. |
| A video does not play | Ask for H.264 with AAC in MP4. Any file can be downloaded. |
| File monitoring unavailable | Usually the inotify limit: `sudo sysctl fs.inotify.max_user_watches=524288`. A regular scan continues meanwhile. |
| Files on `/mnt/c` appear late | Windows drives send no notifications. Keep the data in the Linux file system. |

The server log is `task_data/server.log`.

## Development

```bash
.venv/bin/pip install -e 'app/backend[dev]'
cd app/backend && ../../.venv/bin/python -m pytest -n 8      # real server and sandbox, stand-in for Claude
AVS_LIVE=1 ../../.venv/bin/python -m pytest -k real_claude   # one small task with your Claude account
AVS_LIVE=1 ../../.venv/bin/python -m pytest -k windows_blender   # a small render with Blender on Windows
cd ../frontend && npx tsc --noEmit && npx eslint && npm run build && npx playwright test
```

The browser tests need Chromium once: `npx playwright install chromium`. API documentation of the running app: `/api/docs`. Design, plan and risks: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
