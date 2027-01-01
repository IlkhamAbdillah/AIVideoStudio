# AI Video Studio

AI Video Studio is a local web app for making videos with Claude Code. You write the rules and give an instruction. Claude Code then researches, writes the script, creates the visuals and narration, animates and renders. The app queues the work, keeps it inside its project folder, shows what is happening, and stores every finished version.

It is not a video editor. To change a video, you describe the change and Claude Code makes a new version.

![Project overview with a finished video about volcanoes](docs/images/overview.png)

**Contents:** [Why this project exists](#why-this-project-exists) · [Screenshots](#screenshots) · [Main features](#main-features) · [Tech stack](#tech-stack) · [Project structure](#project-structure) · [How to use it](#how-to-use-it) · [References](#references)

## Why this project exists

Claude Code can already make a video from a terminal. Over many videos and revisions, the same problems come back:

- **The style drifts.** Colours, characters and voices change between scenes. Here, rules are saved once and given to Claude with every task.
- **Files get lost.** Here, each project has a fixed folder structure, and every file is listed with its versions.
- **A revision can destroy a good result.** Here, finished videos are never overwritten.
- **It is hard to see what is going on.** Here, a task page shows the live log, the current step and the result.
- **An agent with full access is a risk.** Here, each task is limited to its own project folder and has to ask before it deletes files or installs software.

## Screenshots

*The screenshots show a real project: a 60-second video in Indonesian about how volcanoes erupt, made with this app.*

**Instructions:** describe the work, or ask for a change to one scene.

![Instruction form with the kind of work, format, scene and files](docs/images/instructions.png)

**Rules:** define the style, characters, places and tone. Every change is kept as a version.

![Rule editor with the project rules](docs/images/rules.png)

**Scripts & scenes:** read the narration and picture of each scene.

![List of scenes with narration and picture descriptions](docs/images/scripts.png)

**Videos:** watch and download every version.

![Video player with technical details and two finished versions](docs/images/videos.png)

**Integrations:** see which tools Claude can use now.

![Integrations page with the status of each tool](docs/images/integrations.png)

**Storage:** check free space, clean up, and move projects to another drive.

![Storage page with free disk space and the size of a project](docs/images/storage.png)

## Main features

- **From instruction to finished video**, in long-form (16:9), short-form (9:16) or both. Each format is composed separately, not cropped from the other.
- **Project chat** for ideas, scripts and feedback. Claude knows the project but can only read there. Rules it suggests are saved with one button. Videos are made only from instructions.
- **Global chat** for ideas for new projects and for changing the global rules. One button turns an idea into a project, another saves a rule.
- **A plan before every new production.** Claude first writes the steps and makes nothing. You start them one by one, or up to the step you choose. A plan you no longer need can be closed.
- **Global library** of characters, places, styles and sounds that every project can use and global rules can name. Music and sound effects that Claude makes are added by themselves and used again.
- **Warning during heavy work:** every page shows when a task works the processor or graphics card hard, and since when.
- **Token information** for every chat answer and the whole chat, with the state of your Claude limits when Claude Code reports it.
- **Three levels of rules:** global rules, project rules and scene instructions. If a request conflicts with a rule, the task stops and shows the change it proposes. **Approve and continue** saves it, or you answer something else.
- **Revisions by description** of a script, scene, visual, the audio or the whole video. Earlier versions stay available.
- **Long renders are not cut off:** the time of running commands does not count towards the time limit of a task.
- **Production queue** with a live log, cancel, retry and continue. Tasks of different projects can run at the same time.
- **Automatic approval, if you want it:** programs that need permission then start by themselves, one at a time, so that the computer stays usable.
- **A limit for the processor:** tasks use at most half of the CPU cores, or the share you choose.
- **CPU, GPU and RAM graphs** while a task runs, as in Task Manager.
- **Asset library** with previews, search and file history.
- **A thumbnail for each project**, uploaded or chosen from its pictures.
- **Checked results:** the size, frame rate and codec of a finished video are checked before a task counts as completed.
- **Isolated tasks:** the Linux kernel stops a task from reading other projects or writing outside its own.
- **Narration, sound effects and music** through AI Voice Studio, narration with **Fish Audio** voices through the connector of your Claude account or your own API key, and **3D animation** with Blender on Linux or Windows.
- **Output folder of your choice**, also on a Windows drive. Finished videos are copied there automatically.
- **Private to your computer by default:** the server accepts only local connections and asks for an access key. Your instructions and the files Claude reads are sent to Anthropic, and narration text goes to the speech service.

## Tech stack

| Part | Technology |
| --- | --- |
| AI agent | Claude Code CLI, with your own Claude account |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic, SQLite |
| Dashboard | Next.js, React, TypeScript, Tailwind CSS, shadcn/ui, SWR |
| Live updates | Server-Sent Events, watchfiles |
| Video and audio | FFmpeg and ffprobe |
| Isolation | Linux Landlock and mount namespaces, Claude Code hooks |
| Optional tools | Remotion, Blender, Manim, Pillow, ImageMagick, AI Voice Studio, Fish Audio |
| Tests | Pytest, Playwright, Ruff, ESLint |

The dashboard is built into static files that the Python server delivers, so only one server runs. [Architecture](docs/ARCHITECTURE.md) explains the design.

## Project structure

```text
AIVideoStudio/
├── start.py            installs, builds and starts everything
├── app/
│   ├── backend/        API, task runner, isolation, tool adapters and tests
│   ├── agent_tools/    the studio command and permission hook that tasks use
│   └── frontend/       web dashboard and browser tests
├── docs/               guides and screenshots
├── projects/           your projects, with all generated files
├── global_rules/       rules for every project
├── global_library/     characters and other material for every project
├── database/           SQLite database and daily backups
├── task_data/          server log, task context and thumbnails
├── config/             access key and your own tools
└── output/             finished videos, if you choose no other folder
```

### Where generated files are saved

Everything Claude makes is first saved in the folder of its project:

```text
projects/project-001-how-volcanoes-erupt/
├── references/         your characters, places, visual style and narrative
├── scripts/            script, scene list and sources
├── assets/             images, audio, music, sfx and animations
├── work/               source files of animations and other working files
├── long_form/
│   ├── scenes/         material for this format only
│   ├── renders/        drafts
│   └── final_video/    finished videos
├── shorts/             the same folders for short-form
├── logs/               logs of the tasks
└── .versions/          earlier versions of files, and a second link to each finished video
```

Each finished video is also **copied to the output folder**:

```text
output folder/
└── project-001-how-volcanoes-erupt/
    ├── Long-form/      how-volcanoes-erupt_long_v001.mp4, …_v002.mp4
    └── Short-form/
```

Choose this folder under **Settings > Output folder**. Under WSL you can use a Windows path such as `C:\Users\me\Videos`. The app never replaces or deletes these copies.

## How to use it

### 1. Install and start

You need:

- Linux with kernel 5.13 or newer, or Windows with WSL 2
- Python 3.12 or newer, with `venv`
- Node.js 20.9 or newer
- FFmpeg: `sudo apt install ffmpeg`
- [Claude Code](https://code.claude.com/docs), signed in: run `claude`, then `/login`

```bash
python3 start.py
```

The first run installs the packages and builds the dashboard. The terminal then shows a sign-in link. Open it once in each browser. After that, use <http://127.0.0.1:8780>. Press Ctrl+C in the terminal to stop.

### 2. Create a project

Open **Projects > New project**. Enter a name, and choose the format, resolution, frame rate and length.

### 3. Write the rules

Open **Rules** in the project and replace the starting text. For example, in **Visual style**:

```text
- Flat 2D illustrations with simple, rounded shapes. No photos.
- Colours: sky #8ECAE6, rock #3D3A45, magma #FF6B1A, text #FFFFFF.
- Labels have four words at most.
```

You can also add pictures and documents under **Assets > references**.

### 4. Think it through in the chat (optional)

Open **Chat** in the project to look for ideas or to discuss the script. Claude can read the project, but cannot change files or start work there. If it suggests an instruction, **Use as instruction** puts the text into the form on **Instructions**, where you can edit and send it. If it suggests a rule, **Add to** saves it in the project's rules.

**Global chat** in the main menu works the same way for everything outside a single project. Ask there for ideas for new videos: **Use as new project** opens the form with the idea filled in. Ask for global rules, and **Add to** or **Replace** saves them for all projects.

### 5. Give an instruction

Open **Instructions**, choose **New production** and describe the video:

```text
Make a 60-second video that explains how volcanoes erupt, for children aged 8 to 12.
Compare the gas in magma with a shaken bottle of soda.
Record the narration first and time the animation to it.
Use Remotion for 2D animation, and add subtitles.
```

Select **Send to Claude**. The task page shows the live log. Claude may ask for permission, for example to install Remotion, or for a decision. To allow everything without being asked, turn on **Approve automatically** under **Production queue**. Tasks use the limits of your Claude account.

### 6. Watch and revise

Open **Videos** to watch the result. To change it, send a revision under **Instructions**. For example, choose **Scene revision**, enter `scene_005` and write:

```text
Make the ash column higher and add more lava sparks. Do not change the narration or the other scenes.
```

The result is a new version. The old one stays.

### 7. Free up space

Open **Storage** to delete drafts and working files, or to move a project to another drive. Under WSL, see also [Shrink the Linux disk](docs/GUIDE.md#shrink-the-linux-disk).

### 8. Run the tests

```bash
.venv/bin/pip install -e 'app/backend[dev]'
(cd app/backend && ../../.venv/bin/python -m pytest -n 8)

cd app/frontend
npx playwright install chromium
npx tsc --noEmit && npx eslint && npm run build
npx playwright test
```

These tests use a stand-in for Claude, so they use no quota. Three live tests in `app/backend` run only when you ask for them:

```bash
AVS_LIVE=1 ../../.venv/bin/python -m pytest -k real_claude       # a small task and a short chat with your Claude account
AVS_LIVE=1 ../../.venv/bin/python -m pytest -k windows_blender   # a small render with Blender on Windows
```

## References

**Project guides**

- [User guide](docs/GUIDE.md): settings, tools, storage, backup, security and troubleshooting
- [Architecture](docs/ARCHITECTURE.md): design, decisions, risks and limits
- [Settings file](.env.example): every option for `.env`
- API reference: <http://127.0.0.1:8780/api/docs> while the app is running

**Main tools**

- [Claude Code](https://code.claude.com/docs)
- [FastAPI](https://fastapi.tiangolo.com/), [SQLAlchemy](https://docs.sqlalchemy.org/), [Next.js](https://nextjs.org/docs), [Tailwind CSS](https://tailwindcss.com/docs), [shadcn/ui](https://ui.shadcn.com/)
- [FFmpeg](https://ffmpeg.org/documentation.html), [Remotion](https://www.remotion.dev/docs) (check its [licence](https://www.remotion.dev/docs/license) for company use), [Blender](https://docs.blender.org/), [Manim](https://docs.manim.community/)
- [Landlock](https://docs.kernel.org/userspace-api/landlock.html), the kernel feature that isolates tasks
