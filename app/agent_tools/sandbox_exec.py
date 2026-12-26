"""Run a program inside a Landlock filesystem sandbox. Standard library only.

    python3 -I sandbox_exec.py POLICY.json -- PROGRAM ARG...
    python3 -I sandbox_exec.py --abi          print the kernel's Landlock ABI (0 = none)

The policy lists what may be reached; everything else is refused by the kernel
for this process and every program it starts. The restriction cannot be undone
from inside. If it cannot be applied the program is NOT started.

Policy keys: rw, ro (lists of paths), hide (paths), env (set), unset (exact
names), unset_prefixes. Missing paths are skipped, so one policy suits many
machines.

Landlock does not control connections to existing Unix sockets, and sockets
such as Docker's or the systemd user bus would let a program start work outside
the sandbox. Paths in "hide" are therefore covered in a private mount namespace.
"""

import ctypes
import json
import os
import stat
import sys

CREATE_RULESET, ADD_RULE, RESTRICT_SELF = (
    444,
    445,
    446,
)  # same numbers on every architecture
PR_SET_NO_NEW_PRIVS = 38
EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = 1, 2, 4, 8
REFER, TRUNCATE = 1 << 13, 1 << 14
ALL_V1 = (1 << 13) - 1
READ = EXECUTE | READ_FILE | READ_DIR
FILE_ONLY = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE
EXIT_SANDBOX = 125
MS_NOSUID, MS_NODEV, MS_BIND, MS_REC, MS_PRIVATE = 2, 4, 4096, 16384, 1 << 18

libc = ctypes.CDLL(None, use_errno=True)


class RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class PathBeneath(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


def abi() -> int:
    if not sys.platform.startswith("linux"):
        return 0
    return max(0, libc.syscall(CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(1)))


def check(result: int, what: str) -> int:
    if result < 0:
        raise OSError(ctypes.get_errno(), f"{what}: {os.strerror(ctypes.get_errno())}")
    return result


def hide(paths: list) -> None:
    present = [p for p in paths if os.path.lexists(p) and os.path.exists(p)]
    if not present:
        return
    uid, gid = os.getuid(), os.getgid()
    check(libc.unshare(0x10000000 | 0x00020000), "private namespace")  # CLONE_NEWUSER | CLONE_NEWNS
    for name, value in (
        ("setgroups", "deny"),
        ("uid_map", f"{uid} {uid} 1"),
        ("gid_map", f"{gid} {gid} 1"),
    ):
        with open(f"/proc/self/{name}", "w", encoding="ascii") as handle:
            handle.write(value)
    check(
        libc.mount(b"none", b"/", None, ctypes.c_ulong(MS_REC | MS_PRIVATE), None),
        "private mounts",
    )
    for path in {os.path.realpath(p) for p in present}:
        if os.path.isdir(path):
            result = libc.mount(
                b"tmpfs",
                path.encode(),
                b"tmpfs",
                ctypes.c_ulong(MS_NOSUID | MS_NODEV),
                b"size=512m",
            )
        else:
            result = libc.mount(b"/dev/null", path.encode(), None, ctypes.c_ulong(MS_BIND), None)
        check(result, f"hide {path}")


def restrict(rw: list, ro: list) -> None:
    version = abi()
    if version < 1:
        raise OSError(0, "this kernel does not support Landlock")
    handled = ALL_V1 | (REFER if version >= 2 else 0) | (TRUNCATE if version >= 3 else 0)
    attr = RulesetAttr(handled)
    ruleset = check(
        libc.syscall(
            CREATE_RULESET,
            ctypes.byref(attr),
            ctypes.c_size_t(ctypes.sizeof(attr)),
            ctypes.c_uint32(0),
        ),
        "create ruleset",
    )
    for paths, access in ((ro, READ), (rw, handled)):
        for path in paths:
            try:
                fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue
            try:
                allowed = access if stat.S_ISDIR(os.fstat(fd).st_mode) else access & FILE_ONLY
                rule = PathBeneath(allowed & handled, fd)
                check(
                    libc.syscall(
                        ADD_RULE,
                        ruleset,
                        ctypes.c_int(1),
                        ctypes.byref(rule),
                        ctypes.c_uint32(0),
                    ),
                    f"allow {path}",
                )
            finally:
                os.close(fd)
    check(libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0), "no_new_privs")
    check(libc.syscall(RESTRICT_SELF, ruleset, ctypes.c_uint32(0)), "restrict")
    os.close(ruleset)


def main() -> int:
    if sys.argv[1:] == ["--abi"]:
        print(abi())
        return 0
    if len(sys.argv) < 4 or sys.argv[2] != "--":
        print("usage: sandbox_exec.py POLICY.json -- PROGRAM ARG...", file=sys.stderr)
        return EXIT_SANDBOX
    try:
        with open(sys.argv[1], encoding="utf-8") as handle:
            policy = json.load(handle)
        prefixes = tuple(policy.get("unset_prefixes", ()))
        env = {k: v for k, v in os.environ.items() if k not in policy.get("unset", ()) and not (prefixes and k.startswith(prefixes))}
        env.update(policy.get("env", {}))
        hide(policy.get("hide", []))
        restrict(policy["rw"], policy["ro"])
    except (OSError, ValueError, KeyError) as error:
        print(f"sandbox: refused to start: {error}", file=sys.stderr)
        return EXIT_SANDBOX
    try:
        os.execvpe(sys.argv[3], sys.argv[3:], env)
    except OSError as error:
        print(f"sandbox: cannot run {sys.argv[3]}: {error}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(main())
