"""Decides about single tool calls before they run: allow, refuse, or ask the user.

This layer gives understandable answers and asks for confirmation. It reads
command text, so it can be fooled; the sandbox underneath cannot.
"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from pathlib import Path

NEVER = {
    "sudo": "Administrator rights are not available to tasks.",
    "su": "Administrator rights are not available to tasks.",
    "doas": "Administrator rights are not available to tasks.",
    "pkexec": "Administrator rights are not available to tasks.",
    "claude": "A task may not start another Claude session.",
    **dict.fromkeys(("docker", "podman", "kubectl", "systemctl", "systemd-run", "service", "crontab", "at", "loginctl"),
                    "Tasks may not control services or containers."),
    **dict.fromkeys(("shutdown", "reboot", "poweroff", "halt", "mkfs", "fdisk", "mount", "umount", "swapoff"),
                    "Tasks may not change the system."),
    **dict.fromkeys(("ssh", "scp", "sftp", "rsync", "nc", "ncat", "netcat", "telnet"),
                    "Tasks may not open remote connections."),
    **dict.fromkeys(("tmux", "screen", "setsid", "nohup", "disown"),
                    "Run commands in the foreground so that the app can follow and stop them."),
    **dict.fromkeys(("gh", "aws", "gcloud", "az"), "Tasks may not act on online accounts."),
}  # fmt: skip
DELETES = {"rm", "rmdir", "unlink", "shred", "truncate"}
SIGNALS = {"kill", "pkill", "killall"}
PROTECTION = {"chmod", "chown", "chattr", "setfacl"}
INSTALLERS = {
    "pip": {"install", "download"}, "pip3": {"install", "download"}, "uv": {"pip", "add", "sync", "tool"}, "pipx": {"install", "run"},
    "npm": {"install", "i", "ci", "add", "init", "create", "exec"}, "pnpm": {"install", "i", "add", "dlx", "create"},
    "yarn": {"install", "add", "dlx", "create"}, "bun": {"install", "add", "x", "create"}, "cargo": {"install"}, "go": {"install", "get"},
    "gem": {"install"}, "apt": {"install"}, "apt-get": {"install"}, "brew": {"install"}, "playwright": {"install"},
}  # fmt: skip
NETWORK = {"curl", "wget", "yt-dlp", "youtube-dl", "aria2c", "git"}
WRAPPERS = {"env", "command", "exec", "time", "nice", "ionice", "xargs", "stdbuf", "then", "do", "else", "elif", "if", "while",
            "until", "!", "{", "eval", "builtin"}  # fmt: skip
SHELLS = {"bash", "sh", "zsh", "dash"}
SEPARATORS = re.compile(r"^[;&|()\n]+$")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n.*?^\s*\2\s*$", re.S | re.M)


@dataclass
class Decision:
    action: str  # allow | deny | ask
    reason: str = ""


@dataclass
class Rules:
    project_dir: Path
    tmp: Path
    confirm_deletes: bool = True
    confirm_installs: bool = True
    allow_web: bool = True

    @property
    def scratch(self) -> tuple[Path, ...]:
        return self.tmp, self.project_dir / "work" / "tmp", self.project_dir / "work" / "cache"


def commands_in(text: str, depth: int = 0) -> list[list[str]]:
    """Split shell text into simple commands. Raises ValueError when it cannot be read."""
    text = HEREDOC.sub("\n", text).replace("\\\n", " ")
    found: list[list[str]] = []
    for inner in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", text):
        if depth < 4:
            found += commands_in(inner[0] or inner[1], depth + 1)
    lexer = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split, lexer.commenters = True, ""
    current: list[str] = []
    for token in [*lexer, ";"]:
        if not SEPARATORS.match(token):
            current.append(token)
            continue
        if current:
            found += _unwrap(current, depth)
        current = []
    return found


def _unwrap(words: list[str], depth: int) -> list[list[str]]:
    while words and (words[0] in WRAPPERS or re.match(r"^\w+=", words[0]) or (words[0].startswith("-") and len(words) > 1)):
        words = words[1:]
    if words and words[0] == "timeout":
        words = words[1:]
        while words and (words[0].startswith("-") or re.match(r"^[\d.]+[smhd]?$", words[0])):
            words = words[1:]
        return _unwrap(words, depth)
    if not words:
        return []
    words = [Path(words[0]).name or words[0], *words[1:]]
    out = [words]
    if words[0] in SHELLS and "-c" in words[:-1] and depth < 4:
        out += commands_in(words[words.index("-c") + 1], depth + 1)
    if words[0] == "find":
        if "-delete" in words:
            out.append(["rm", *_find_roots(words)])
        for flag in ("-exec", "-execdir", "-ok"):
            if flag in words[:-1]:
                out += [[*c, *_find_roots(words)] for c in _unwrap(words[words.index(flag) + 1 :], depth)]
    return out


def _find_roots(words: list[str]) -> list[str]:
    roots = []
    for word in words[1:]:
        if word.startswith(("-", "(", "!")):
            break
        roots.append(word)
    return roots or ["."]


def _in_scratch(rules: Rules, words: list[str]) -> bool:
    """True when every file argument clearly lies in a temporary folder."""
    targets = [w for w in words if not w.startswith("-") and w not in ("{}", "+", ";")]
    for target in targets:
        target = re.sub(r"^\$\{?TMPDIR\}?", str(rules.tmp), target)
        if "$" in target or "`" in target:
            return False
        path = Path(target) if target.startswith("/") else rules.project_dir / target
        resolved = path.resolve()
        if not any(resolved != root and resolved.is_relative_to(root) for root in rules.scratch):
            return False
    return bool(targets)


def judge_command(text: str, rules: Rules) -> Decision:
    if re.search(r"GALLIUM_DRIVER\W{0,3}d3d12", text):
        return Decision(
            "deny", "Linux programs may not use the graphics card this way under WSL. It can crash the whole computer. Use Blender, or the processor."
        )
    try:
        commands = commands_in(text)
    except (ValueError, RecursionError):
        # Unusual quoting. Look for the words instead, and ask rather than guess.
        words = set(re.findall(r"[\w.-]+", HEREDOC.sub("\n", text)))
        if hit := words & NEVER.keys() - {"at", "service"}:
            return Decision("deny", NEVER[sorted(hit)[0]])
        if rules.confirm_deletes and words & (DELETES | SIGNALS | PROTECTION):
            return Decision("ask", "The command may delete files, and it is too complex to check automatically.")
        return Decision("allow")
    ask = ""
    for name, *arguments in commands:
        if name in NEVER:
            return Decision("deny", NEVER[name])
        if name.lower().endswith((".exe", ".bat", ".cmd", ".ps1")):
            return Decision("deny", "Tasks may not start Windows programs.")
        first = next((a for a in arguments if not a.startswith("-")), "")
        if not rules.allow_web and (name in NETWORK - {"git"} or (name == "git" and first in ("clone", "fetch", "pull"))):
            return Decision("deny", "Web access is turned off in Settings.")
        if name == "git" and first in ("push", "remote"):
            return Decision("deny", "Tasks may not publish to a Git server.")
        if name == "dd" and any(a.startswith("of=/dev/") for a in arguments):
            return Decision("deny", "Tasks may not write to devices.")
        if name in DELETES and rules.confirm_deletes and not _in_scratch(rules, arguments):
            ask = ask or "This deletes or empties files."
        elif name == "git" and rules.confirm_deletes and (first in ("clean", "restore") or (first == "reset" and "--hard" in arguments)):
            ask = ask or "This discards files."
        elif name in PROTECTION and rules.confirm_deletes and not _harmless_mode(name, arguments):
            ask = ask or "This changes file protection. Finished videos are write-protected on purpose."
        elif name in SIGNALS and arguments[:1] != ["-0"]:
            ask = ask or "This stops running programs."
        elif rules.confirm_installs and _installs(name, arguments, first) and not _installed(name, first, rules):
            ask = ask or "This downloads and installs software into the project."
    return Decision("ask", ask) if ask else Decision("allow")


def _harmless_mode(name: str, arguments: list[str]) -> bool:
    return name == "chmod" and bool(arguments) and bool(re.fullmatch(r"[ua]?\+x", arguments[0]))


def _installed(name: str, package: str, rules: Rules) -> bool:
    """`npx tool` for a tool that is already in the project downloads nothing."""
    if name not in ("npx", "bunx") or not re.fullmatch(r"[\w@.-]+", package):
        return False
    return any(rules.project_dir.glob(f"work/**/node_modules/.bin/{package}")) if (rules.project_dir / "work").is_dir() else False


def _installs(name: str, arguments: list[str], first: str) -> bool:
    if name in INSTALLERS:
        return first in INSTALLERS[name]
    if name in ("npx", "bunx"):
        return "--no-install" not in arguments and "--no" not in arguments
    if re.fullmatch(r"python[\d.]*", name) and "-m" in arguments[:-1]:
        module = arguments.index("-m") + 1
        return arguments[module] == "pip" and "install" in arguments[module:]
    return False


def judge_url(url: str) -> Decision:
    local = re.match(r"^\w+://(localhost|127\.|0\.0\.0\.0|\[|10\.|192\.168\.|169\.254\.)", url)
    return Decision("deny", "Tasks may not open local addresses.") if local else Decision("allow")


def judge_file(tool: str, raw: str, rules: Rules, readable: list[Path], writable: list[Path]) -> Decision:
    path = (Path(raw) if raw.startswith("/") else rules.project_dir / raw).resolve()
    if tool == "Read":
        if any(path.is_relative_to(r) for r in (rules.project_dir, rules.tmp, *readable)):
            return Decision("allow")
        return Decision(
            "deny",
            "That file is outside this project. The user can add its folder under Settings > Folders tasks may read, or upload the file as a reference.",
        )
    if any(path.is_relative_to(w) for w in (*writable, rules.tmp)):
        return Decision("allow")
    if path.is_relative_to(rules.project_dir):
        return Decision(
            "deny",
            "That file is protected for this task. Rules, references and project records are changed only by the user. "
            "Report the change you need in your final result instead.",
        )
    return Decision("deny", "Tasks may only write inside their own project.")
