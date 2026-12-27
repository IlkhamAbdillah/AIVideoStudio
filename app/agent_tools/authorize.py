"""PreToolUse hook: asks AI Video Studio about each tool call and waits for the user when needed.

Anything unexpected refuses the call; a broken check must not mean "allowed".
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request


def ask(method, path, body=None):
    request = urllib.request.Request(
        os.environ["AVS_AGENT_URL"] + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            "Authorization": "Bearer " + os.environ["AVS_TASK_TOKEN"],
            "Content-Type": "application/json",
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=30) as response:
        return json.load(response)


def deny(reason):
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def main():
    try:
        event = json.load(sys.stdin)
        answer = ask(
            "POST",
            "/authorize",
            {
                "tool": event["tool_name"],
                "input": event["tool_input"],
                "id": event.get("tool_use_id"),
            },
        )
        failures = 0
        while answer["decision"] == "pending":
            time.sleep(2)
            try:
                answer = ask("GET", "/approvals/%d" % answer["approval_id"])
                failures = 0
            except urllib.error.URLError:
                failures += 1
                if failures > 5:
                    raise
        if answer["decision"] != "allow":
            deny(answer.get("reason") or "The user did not allow this.")
    except Exception as error:
        deny("AI Video Studio could not check this action (%s), so it was not run." % type(error).__name__)


main()
