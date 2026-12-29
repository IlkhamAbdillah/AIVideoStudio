"""`studio`: the command a task uses to reach AI Video Studio. Standard library only.

It runs inside the sandbox and only holds the token of its own task.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

# Longer than the longest Blender run plus the longest wait for an approval; the app itself sets the real limits.
TIMEOUT = 40 * 3600


def call(path, body=None):
    request = urllib.request.Request(
        os.environ["AVS_AGENT_URL"] + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": "Bearer " + os.environ["AVS_TASK_TOKEN"],
            "Content-Type": "application/json",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=TIMEOUT) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            problem = json.load(error)["error"]
        except (ValueError, KeyError):
            problem = {"message": "HTTP %d" % error.code}
        print("error: " + problem.get("message", ""), file=sys.stderr)
        for key in ("hint", "details"):
            if problem.get(key):
                print("%s: %s" % (key, problem[key]), file=sys.stderr)
        sys.exit(1)
    except (urllib.error.URLError, OSError) as error:
        sys.exit("error: AI Video Studio did not answer (%s)" % error)


def relative(path):
    """Paths may be given relative to the current folder; the app wants them relative to the project."""
    root = os.path.realpath(os.environ["AVS_PROJECT_DIR"])
    full = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(path))), os.path.basename(path))
    result = os.path.relpath(full, root)
    if result.startswith(".."):
        sys.exit("error: the file must be inside the project folder")
    return result


def main():
    parser = argparse.ArgumentParser(prog="studio", description="Tools of AI Video Studio. Results are JSON.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capabilities", help="which production tools work right now")
    new = commands.add_parser("next-version", help="the path for the next video of a format")
    new.add_argument("--format", choices=("long", "short"), required=True)
    new.add_argument("--draft", action="store_true")
    commands.add_parser("probe", help="facts about a media file").add_argument("file")
    check = commands.add_parser("check", help="check a video against the project settings")
    check.add_argument("--format", choices=("long", "short"), required=True)
    check.add_argument("file")

    voice = commands.add_parser("voice", help="narration").add_subparsers(dest="action", required=True)
    voices = voice.add_parser("list")
    voices.add_argument("--search", default="")
    voices.add_argument("--language", default="")
    say = voice.add_parser("generate")
    for item in (voices, say):
        item.add_argument("--provider", choices=("voice_studio", "fish_audio"))
    source = say.add_mutually_exclusive_group(required=True)
    source.add_argument("--text")
    source.add_argument("--text-file")
    for name in ("--voice", "--language", "--style"):
        say.add_argument(name)
    say.add_argument("--pace", choices=("slow", "normal", "fast"))
    say.add_argument("--out", required=True)

    save = voice.add_parser("save", help="store speech that was made with the Fish Audio tools")
    save.add_argument("--url", required=True)
    save.add_argument("--out", required=True)

    sound = commands.add_parser("sound", help="stored sound effects and music").add_subparsers(dest="action", required=True)
    listing = sound.add_parser("list")
    listing.add_argument("--search", default="")
    copy = sound.add_parser("copy")
    copy.add_argument("--name", required=True)
    copy.add_argument("--out", required=True)
    for item in (listing, copy):
        item.add_argument("--kind", choices=("sfx", "music"), required=True)

    blender = commands.add_parser("blender", help="run a script in Blender")
    blender.add_argument("--script", required=True)
    blender.add_argument("--out", required=True, help="folder for the results")
    blender.add_argument("--blend")
    blender.add_argument("values", nargs="*", help="after --: passed on to the script")

    a = parser.parse_args()
    if a.command == "capabilities":
        out = call("/capabilities")
    elif a.command == "next-version":
        out = call("/next-version", {"format": a.format, "draft": a.draft})
    elif a.command == "probe":
        out = call("/probe", {"path": relative(a.file)})
    elif a.command == "check":
        out = call("/check", {"path": relative(a.file), "format": a.format})
    elif a.command == "voice" and a.action == "list":
        query = {"provider": a.provider, "search": a.search, "language": a.language}
        out = call("/voice/list?" + urllib.parse.urlencode({k: v for k, v in query.items() if v}))
    elif a.command == "voice" and a.action == "save":
        out = call("/voice/save", {"url": a.url, "out": relative(a.out)})
    elif a.command == "voice":
        text = a.text
        if a.text_file:
            with open(a.text_file, encoding="utf-8") as handle:
                text = handle.read()
        out = call(
            "/voice/generate",
            {
                "provider": a.provider,
                "text": text,
                "voice": a.voice,
                "language": a.language,
                "style": a.style,
                "pace": a.pace,
                "out": relative(a.out),
            },
        )
    elif a.command == "sound" and a.action == "list":
        out = call("/sound/list", {"kind": a.kind, "search": a.search})
    elif a.command == "sound":
        out = call("/sound/copy", {"kind": a.kind, "name": a.name, "out": relative(a.out)})
    else:
        out = call(
            "/blender",
            {
                "script": relative(a.script),
                "out": relative(a.out),
                "blend": relative(a.blend) if a.blend else None,
                "values": a.values,
            },
        )
    print(json.dumps(out, indent=1, ensure_ascii=False))
    if a.command == "check" and not out["ok"]:
        sys.exit(1)


main()
