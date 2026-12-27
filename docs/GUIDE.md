# User guide

Settings, external tools, storage, backup and problem solving. For a first start, see the [README](../README.md).

## Tasks that need you

A task can stop and ask you:

- **Claude asks for your permission:** shown on every page, for example before files are deleted.
- **Needs your decision:** the request conflicts with a rule, or Claude has a question. Claude does not change rules. Edit the rule or say what to do instead, then answer on the task page.

### Approve automatically

Turn this on under **Production queue**, in **Settings**, or on a request itself. Requests to delete files, install software and run Blender scripts are then allowed without you.

- **One at a time:** the next program starts when the one before has finished, also across projects. This keeps the computer usable. With manual approval, programs you allow together also run together.
- It applies at once, also to running tasks and open requests. You can turn it off at any time.
- Actions that are always refused stay refused. Every request is listed on its task page as "Approved automatically".
- Only programs that need approval take turns. Other work, for example a render with FFmpeg or Remotion, is not held back. To limit that too, lower "Tasks at the same time" or the [processor share](#limit-the-processor) in Settings.

### Limit the processor

Drawing frames with Python, Remotion and encoding video with FFmpeg run on the CPU. Only Blender uses the graphics card. So that the computer stays usable, all tasks together get half of the processor cores. Blender gets the same number of threads. Change it under **Settings > Processor share for tasks**: a lower number is slower but calmer. Tasks are also told to run one render at a time.

Linux programs are not put on the graphics card under WSL. This has crashed a computer with an Intel graphics driver, so the app refuses commands that switch it on.

### CPU, GPU and RAM

The production queue and the page of a running task show the CPU, GPU and RAM use of the last five minutes. Under WSL these are the numbers of Windows, as in Task Manager, so Blender on Windows is included. GPU is the busiest part of the graphics card, for example 3D or video. It is not shown on Linux without Windows. The app measures only while a task runs or a page with the graphs is open, and stores nothing.

After a failure or cancellation, **Continue** resumes the same Claude session. **Start over** begins a new one with the files as they are.

Tasks use your Claude account. In **Settings** you can choose the model and effort, and limit cost, time and the number of parallel tasks.

## Chat

Each project can have several chats. For every message, Claude receives the current rules, file list, videos and earlier tasks.

- A chat can only read the project, and the web if **Settings** allows it. It has no tools for writing or running commands, and the kernel gives it no writable project folder.
- It also works while a task is running. An answer may take up to 15 minutes, and you can stop it.
- Chats use the limits of your Claude account, with the model, effort and spending limit from **Settings**. The spending limit counts for each answer.
- A task does not see the chat. Put everything it needs into the instruction.
- Ask for rules, and each one gets a button that saves it in the right rule file of the project. **Add to** puts it at the end. **Replace** exchanges the whole file, after a question. The earlier text stays available as a version under **Rules**. Global rules have no button.
- Claude Code removes old sessions after some time. The chat then continues with the latest part of its saved text.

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

Windows programs are not covered by the isolation, so a Blender script can reach all your files. Therefore you see each new script and allow it once per task. You can turn the question off in Settings, or [approve automatically](#approve-automatically). If the command that asked for Blender ends, for example at its time limit, the app stops that Blender too.

## Files and backup

You may add or change project files yourself; the app notices. Deleting a project moves its folder to `projects/.trash` (for a stored project, to `.trash` beside it). Nothing empties that folder.

**Backup:** the daily backup covers the database only. To save everything, stop the app and copy these folders. **Restore:** stop the app, copy a file from `database/backups/` over `database/studio.db`, delete `studio.db-wal` and `studio.db-shm`, and start.

## Security

- The server accepts only this computer and asks for the access key.
- The kernel limits each task: it can write in its own project only, and cannot read other projects, your home folder, or the app's keys and database.
- Deleting files, installing software and running scripts in Blender for Windows need your permission by default. Automatic approval removes this check: a Blender script could then reach all your files without you seeing it first. Administrator commands, remote logins, containers and service control are refused.

Known limits are listed in [docs/ARCHITECTURE.md](ARCHITECTURE.md#risks-and-limits).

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
