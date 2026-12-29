"""The Fish Audio server among the MCP servers of the user's own Claude Code, usually a connector of the claude.ai account.

Contract: https://docs.fish.audio/overview/mcp and https://code.claude.com/docs/en/mcp. Claude Code makes the calls itself,
with the sign-in it already has. This app never sees that sign-in. It only decides which tools a task gets.
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

HOST = "https://api.fish.audio/"
READ = ("search_voices", "get_voice", "get_speech", "list_speech_history", "get_credit_balance")
SPEAK = "text_to_speech"
TOOLS = (*READ, SPEAK)
GOOD_FOR, BAD_FOR = 600, 30  # seconds; asking makes Claude Code contact every server of the user
ADD = "Add https://api.fish.audio/mcp at https://claude.ai/customize/connectors and sign in, then check again."


@dataclass
class State:
    prefix: str = ""  # of the tool names, when it works
    problem: str = ""
    fix: str = ""


def tool_prefix(server: str) -> str:
    """The tool names that Claude Code makes from the name of a server."""
    name = re.sub(r"[^A-Za-z0-9_-]", "_", server)
    if server.startswith("claude.ai "):
        name = re.sub(r"_+", "_", name).strip("_")
    return f"mcp__{name}__"


def read_state(listing: str) -> State:
    """Finds Fish Audio in the answer of `claude mcp list`, by its address and not by the name the user gave it."""
    found = re.findall(rf"^(.+?): {re.escape(HOST)}mcp/?(?: \(\w+\))? - (.+)$", listing, re.MULTILINE)
    for name, status in found:
        if "✔" in status:
            return State(prefix=tool_prefix(name.strip()))
    if any("auth" in status.lower() for _, status in found):
        return State(problem="Claude Code found the Fish Audio connection, but it is not signed in.",
                     fix="Sign in at https://claude.ai/customize/connectors, or with /mcp in Claude Code.")  # fmt: skip
    if found:
        return State(problem="The Fish Audio connection does not answer.", fix="Check the internet connection, then check again.")
    return State(problem="Claude Code on this computer has no Fish Audio connection.", fix=ADD)


class Connector:
    def __init__(self, listing: Callable[[], str]) -> None:
        self._listing = listing
        self._lock = threading.Lock()
        self._state: State | None = None
        self._checked = 0.0

    def state(self, fresh: bool = False) -> State:
        with self._lock:
            age = time.monotonic() - self._checked
            if self._state is None or fresh or age > (GOOD_FOR if self._state.prefix else BAD_FOR):
                try:
                    self._state = read_state(self._listing())
                except (OSError, subprocess.SubprocessError):
                    self._state = State(problem="Claude Code did not say which connections it has.", fix="Check again in a minute.")
                self._checked = time.monotonic()
            return self._state

    def forget(self) -> None:
        with self._lock:
            self._state = None


def refusal(tool: str, data: dict, planning: bool) -> str:
    """Why a task may not use this tool of the server, or nothing. `tool` is the name without its prefix."""
    if tool not in TOOLS:
        return "Tasks may only search voices and make speech with the Fish Audio connection."
    if tool == SPEAK and planning and data.get("dry_run") is not True:
        return "This task only plans. Set dry_run to true to learn the price. Speech is made when the user starts a step."
    return ""


GUIDE = """Narration can come from Fish Audio through the connection of the user's account, with these tools of yours (find them with ToolSearch):
{names}
- Use it when the rules or the request name a Fish Audio voice, and do not replace that voice by another one. A link https://fish.audio/m/ID
  ends in the voice_id. If a name fits several voices, ask the user which one is meant.
- text_to_speech costs credits for every character. The user has allowed it for the narration of this task, so do not ask before each call.
  get_credit_balance tells the credits left and the longest text of one call (tts_max_text_bytes_per_call). dry_run: true tells the price
  for free. If the credits are not enough for the whole narration, stop before you begin and tell the user the numbers.
- Try the voice with one short sentence first, make each scene once, and reuse finished audio. Split a longer text between sentences.
  If a call answers with a task_id, ask get_speech until it is ready. If an answer is lost, look in list_speech_history before you pay again.
- Then store the audio in the project at once, with the audio_url of the answer:
  studio voice save --url AUDIO_URL --out assets/audio/scene_001_v1.mp3
- `studio voice generate` cannot make Fish Audio speech here. Use the tools above.
- Directions go into the text in square brackets, for example [excited] or [short pause].{model}"""


def guide(prefix: str, model: str) -> str:
    chosen = f'\n- The user chose the model "{model}".' if model else ""
    return GUIDE.format(names=", ".join(prefix + name for name in TOOLS), model=chosen)
