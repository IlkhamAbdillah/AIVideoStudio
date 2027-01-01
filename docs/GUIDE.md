# User guide

Settings, external tools, storage, backup and problem solving. For a first start, see the [README](../README.md).

## Plan first, then make

A request with the kind of work **New production** always starts with a plan. Claude reads the rules, files and libraries, but it has no tools for writing or running commands yet. The task then shows **Plan ready**, and nothing is made until you start a step. Revisions and general instructions run at once, without a plan.

- **Start step 1** carries out one step. **Run up to step 4** carries out all steps up to that one, one after the other.
- Only the titles of the steps are shown. Click a title to read what is done in it. The description of a project opens the same way.
- You find the open plan on the overview of the project and on the page of each of its tasks. The project shows it until every step is done or the plan is closed.
- A step that fails, is cancelled or needs your decision holds back the later ones. After your answer the series goes on; after a cancellation you start it again.
- **Stop after this step** lets the running step finish and starts no more.
- **Close plan** puts a plan away although steps are left. Nothing is deleted, and tasks and files stay. If you stopped a plan yourself, by cancelling a step or with **Stop after this step**, and then send another instruction, the app closes the plan for you. If you only pause between steps, the plan stays open.
- To go on with a closed plan, open its task or one of its steps under **Tasks & logs** and choose **Open again**. Continuing a cancelled step opens it too.
- **Change the plan** on the task page: say what should be different, and a new plan takes the place of the old one. This is possible until the first step has started. Later, give changes as a new instruction or as an answer to a step.
- A step that Claude expects to work the CPU or GPU hard is marked, with the reason. This is Claude's estimate; the warning described [below](#warning-during-heavy-work) is measured.

## Project thumbnail

The overview of a project has a **Thumbnail**, which is then shown on its card instead of the pictures from the videos. The card is then as wide as the thumbnail, but never too narrow for its text.

- **Upload picture** adds the file to `assets/thumbnails/` of the project and uses it.
- To use a picture that is already in the project, also one that Claude made, open it under **Assets** and choose **Use as thumbnail**.
- **Remove** takes the thumbnail away but keeps the file. If the file itself is deleted, the card shows the videos again.

The thumbnail is for the app only. It is not built into a video or copied to the output folder.

## Global library

**Global library** in the main menu holds material for all projects: characters, places, styles, sounds, or folders of your own. It is the folder `global_library/`, which you may also fill yourself.

- Make one folder for each character, with pictures and a short text about what must never change.
- **Copy reference** gives you the name for a rule, for example `global_library/characters/budi/`. Write it in a global rule, a project rule or an instruction: "The presenter is always `global_library/characters/budi/`."
- **Music and sound effects are collected.** When a task ends, the app copies new audio from `assets/music/` and `assets/sfx/` of the project to `global_library/audio/`, with names such as `music_<project>_<name>.wav`. Claude looks there before it makes a new sound. The same sound is never added twice, and one that you removed does not come back while it is in the trash. Narration and finished mixes stay in the project. After a failed or cancelled task nothing is copied until it is continued and ends well.
- Every task and chat gets the list of entries and can read them. None can change them. Claude copies what it uses into the project, so a finished project does not change when you edit the library.
- Drag a file or folder onto another folder to move it, or onto a name in the path at the top to move it up. You can also drop files from Windows Explorer on the page or on a folder.
- Moving changes the reference. If a rule still uses the old one, the app names the rule file, and you change it there.
- Adding or moving a file never replaces another one. Removed entries go to `global_library/.trash`, which nothing empties.

## Tasks that need you

A task can stop and ask you:

- **Claude asks for your permission:** shown on every page, for example before files are deleted.
- **Needs your decision:** the request conflicts with a rule, or Claude has a question. Claude does not change rules.
  - If Claude proposes an exact change, you see the old and the new text. **Approve and continue** saves the changes you leave selected as new versions of the rule files, and Claude goes on. A change of a global rule is marked, because it applies to every project. If the file has changed meanwhile and the text no longer fits, nothing is saved.
  - Otherwise edit the rule or say what to do instead, then answer on the task page.
  - Your answer stays in the task that asked, and that task goes on. A revision keeps its number, however often Claude asks. The questions and your answers are listed under **Your decisions**, and in the revision history of the project.
  - In projects from before this change, each answer was a task and a revision of its own. They are shown as one task under its first number, with the state of the newest, and revisions are counted without them. The files in the `revisions/` folder of the project keep their old numbers, so there a new revision can have a higher number.
- **A task that was limited to one format needs a shared folder:** select **Let Claude change shared files too** with your answer. A new production is never limited, because scripts and sound belong in the shared folders.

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

### Warning during heavy work

While a task works the computer hard, every page shows a notice with the task, the program and the time since it began. The start and the end are also in the log of the task and in the activity list.

- **Processor:** the task and the programs it started use more than 60% of the cores that tasks may use, for about six seconds. The notice goes when it has been calmer for ten seconds. With several tasks at once, each is measured by itself.
- **Graphics card:** Blender is running for a task. The use of the card cannot be measured for each program, so look at the graphs for the numbers.

### Long renders

- The **time limit** in Settings counts only the work of Claude. While a command runs, for example a render, it stands still. "Stop after silence" does not count then either.
- **Longest command** in Settings limits one single command. The default is 6 hours.
- Claude is told to save pictures one by one and to skip finished ones, so an interrupted render can go on where it stopped. It is not a separate queue: a render ends when its task is cancelled or the app closes.

### Continue or start over

After a failure or cancellation, **Continue** resumes the same Claude session and keeps its temporary files. **Start over** begins a new one with the files as they are.

Tasks use your Claude account. In **Settings** you can choose the model and effort, and limit cost, time and the number of parallel tasks.

## Chat

Each project can have several chats. For every message, Claude receives the current rules, file list, videos and earlier tasks.

- A chat can only read the project, and the web if **Settings** allows it. It has no tools for writing or running commands, and the kernel gives it no writable project folder.
- It also works while a task is running. An answer may take up to 15 minutes, and you can stop it.
- Chats use the limits of your Claude account, with the model, effort and spending limit from **Settings**. The spending limit counts for each answer.
- A task does not see the chat. Put everything it needs into the instruction.
- Ask for rules, and each one gets a button that saves it in the right rule file of the project. **Add to** puts it at the end. **Replace** exchanges the whole file, after a question. The earlier text stays available as a version under **Rules**. Global rules have no button in the chat of a project.
- Under each answer you see the tokens Claude Code reported for it, and below the message field the sum for the chat. "Read" is everything Claude received: rules, the earlier conversation, files and your message, for each step of the answer. So it grows with the length of a chat; the part from the cache costs much less. The price is what the API would charge, not what a subscription costs you. An answer that you stop has no report and is not counted.
- Claude Code removes old sessions after some time. The chat then continues with the latest part of its saved text.

**Global chat** in the main menu belongs to no project. Claude receives the global rules and the names, formats and descriptions of your projects there, but it cannot read project files. It has the same limits as a project chat.

- An idea that is ready gets the button **Use as new project**. It opens the form for a new project, where you can change everything before you create it.
- A global rule gets **Add to** or **Replace**, as in a project. It then applies to every project, from the next task on. Earlier versions stay available under **Global rules**.

## Configuration

- **In the app:** Settings and Integrations.
- **At start:** copy `.env.example` to `.env`.
- **Your own command line tools:** copy `config/tools.example.json` to `config/tools.json` and edit it. Tasks are told about a tool when its `check` command succeeds.

### AI Voice Studio

The app uses its REST API if it is running, otherwise its `voice` command. It never opens its database. The form for instructions shows whether it can be used now, together with the other tools.

With both apps side by side (`../ttsStudio`), no setup is needed. Otherwise set `AVS_VOICE_URL`, `AVS_VOICE_TOKEN_FILE` and `AVS_VOICE_CLI`.

The first list of a large sound folder on a Windows drive can take minutes, because Voice Studio looks into every file. The app waits up to five minutes and shows Claude at most 100 sounds at once.

### Fish Audio

There are two ways to use Fish Audio voices. Both are under **Integrations > Fish Audio**.

**The connection of your Claude account (recommended).** If you added Fish Audio as a connector in Claude (`https://api.fish.audio/mcp` at [claude.ai/customize/connectors](https://claude.ai/customize/connectors)), Claude Code on this computer has it too when it is signed in to the same account. Press **Use the connection** and confirm. A server that you added with `claude mcp add --scope user --transport http fish-audio https://api.fish.audio/mcp` works as well.

- **What tasks get:** voice search, speech, your recent speech and your credits. They get no other tool of Fish Audio, such as cloning or video, and none of your other connectors. A task that only plans can ask for prices but cannot make speech. The project chat has no connection.
- **Cost:** speech uses the credits of your Fish Audio plan first, 1 credit per byte of text, which is one letter in English or Indonesian. Claude does not ask before each narration.
- **Limits of your plan:** Fish Audio sets the longest text of one call. Claude splits longer texts. Look at the terms of your plan before you publish a video.
- **If it does not work:** press **Check again**. `claude mcp list` in a terminal shows what Claude Code sees. Connectors do not load when Claude Code uses `ANTHROPIC_API_KEY` instead of a claude.ai sign-in.

**An API key.** Paste a key from [fish.audio/app/api-keys](https://fish.audio/app/api-keys/). The app checks it before it saves it. It needs the permissions Text to Speech and reading models. A key from fish.ai, which is for voice agents, cannot make speech.

- **Cost:** a key needs API credit, which is separate from the credits of the plan. The model **S3 Pro, free** costs nothing within its fair-use limits and works only with a key. Set a spending limit for the key at Fish Audio if you want one.
- **Safety:** the key is in `config/fish_audio_key`, which only your user account can read. It is never shown again, and tasks cannot read it.

If both are set up, the connection is used.

**Which voice:** name it in the instruction or in the project rules, best with its id or its fish.audio link, because many voices share a name. Example: "Use the Fish Audio voice https://fish.audio/m/… for the narrator."

**Privacy:** Fish Audio receives the text to speak and the id of the voice. Speech made with the connection has a permanent link that anyone who has it can open.

### Output folder

Every finished video is also copied to the output folder, as `<project>/Long-form/…` or `<project>/Short-form/…`. Choose the folder under **Settings > Output folder**, by path (`C:\Users\me\Videos`) or with Browse. The default comes from `AVS_OUTPUT_DIR` in `.env`, otherwise it is `output/` here.

- Copies are never replaced or deleted. If you delete one, it is not made again.
- After a change of folder, new videos go to the new one. Existing copies stay where they are.
- Drafts and working files stay in the project folder. That folder should stay on the Linux drive: Windows drives are slow from WSL, above all with many small files, and send no change notifications.

### Storage

The **Storage** page shows the space that is really left, and the size of each project folder. Temporary files of its tasks are shown separately: they are in `task_data/`, not in the project folder, and can become larger than the project itself.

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

## Folders tasks may read

A task reads only its own project and the global library. To let it look into another folder, for example an earlier project, add the full path under **Settings > Folders tasks may read** and confirm.

- Linux paths and Windows paths both work: `/home/me/…/projects/project-004-name`, `\\wsl.localhost\Ubuntu\home\me\…` or `C:\Users\me\Pictures`.
- The setting applies to the tasks and chats of all projects. They can read the folder, but not write there.
- You can open single projects, not the whole `projects/` folder.
- Tasks go on without a folder that no longer exists. After moving a project to another drive, enter its new path.

## Files and backup

You may add or change project files yourself; the app notices. Deleting a project moves its folder to `projects/.trash` (for a stored project, to `.trash` beside it). Nothing empties that folder.

**Backup:** the daily backup covers the database only, not your projects, rules or the global library. To save everything, stop the app and copy these folders. **Restore:** stop the app, copy a file from `database/backups/` over `database/studio.db`, delete `studio.db-wal` and `studio.db-shm`, and start.

## Security

- The server accepts only this computer and asks for the access key.
- The kernel limits each task: it can write in its own project only, and cannot read other projects unless you [open them](#folders-tasks-may-read), your home folder, or the app's keys and database.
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
| A task stopped after silence | Claude itself gave no sign for longer than "Stop after silence" in Settings. Use Continue. Running commands do not count. |
| A render was cut off | It was longer than "Longest command" in Settings, or than the time Claude gave it. Raise the limit, then use Continue. |
| A video does not play | Ask for H.264 with AAC in MP4. Any file can be downloaded. |
| File monitoring unavailable | Usually the inotify limit: `sudo sysctl fs.inotify.max_user_watches=524288`. A regular scan continues meanwhile. |
| Files on `/mnt/c` appear late | Windows drives send no notifications. Keep the data in the Linux file system. |

The server log is `task_data/server.log`.
