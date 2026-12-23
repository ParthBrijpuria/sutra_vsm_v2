"""Workspace sandbox rules for the PreToolUse hook (Q22, policy in docs/sandbox.md).

The sandbox stops **writes and destructive actions** outside a unit's own folder, and any
access to Sutra's state (`<workspace>/.sutra/`). It does not stop reading:

- **Read / execute anywhere** (interpreters, tools on PATH, `C:\\Program Files`, the home
  directory's tool installs, the whole project workspace including `_interfaces/`), except
  `.sutra/` and a short list of credential stores (`~/.ssh`, `~/.aws`, `~/.claude`, ...).
- **Write only** inside the unit's folder and the `_interfaces/<id>/` folders of interfaces
  the unit provides (`write_roots`, computed by the runner). Temporary files go in
  `scratch/` inside the unit's folder.

File tools are checked exactly. Shell commands are parsed best-effort (accepted in Q22):
quote-aware tokens (a Windows path with spaces inside quotes stays one token), simple
variable assignments (`X=...`, `$x = '...'`) and `cd` are followed, and only tokens in a
**write position** (redirect targets, `rm`/`mkdir`/`cp`-destination/`Out-File`/`sed -i`/...)
must lie inside the write roots. Every other path-shaped token is checked only against the
read deny list, so a regex such as `/server[.]py/` is never mistaken for a write.
Not covered: writes made by programs the command runs (`python -c "open(...,'w')"`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

READ_TOOLS: dict[str, tuple[str, ...]] = {
    "Read": ("file_path",),
    "NotebookRead": ("notebook_path",),
    "Glob": ("path",),
    "Grep": ("path",),
    "LS": ("path",),
}
WRITE_TOOLS: dict[str, tuple[str, ...]] = {
    "Write": ("file_path",),
    "Edit": ("file_path",),
    "MultiEdit": ("file_path",),
    "NotebookEdit": ("notebook_path",),
}
FILE_TOOLS_PATH_KEYS: dict[str, tuple[str, ...]] = {**READ_TOOLS, **WRITE_TOOLS}
SHELL_TOOLS = ("Bash", "PowerShell")
HOOK_MATCHER = "|".join([*FILE_TOOLS_PATH_KEYS, *SHELL_TOOLS])

STATE_DIR = ".sutra"
INPUTS_DIR = "inputs"  # the user's attachments (docs/attachments.md): readable by every unit, writable by none
SCRATCH_DIR = "scratch"
# Credential stores under the home directory: never readable by a unit.
SECRET_HOME_PATHS = (
    ".ssh", ".aws", ".azure", ".gnupg", ".claude", ".config/gh", ".config/gcloud", ".docker", ".kube",
    ".git-credentials", ".netrc", "_netrc", ".pypirc", ".npmrc",
)
# Write targets that discard output.
SINKS = {"/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty", "nul", "$null", "con", "nul:"}

_STATE_TEXT = re.compile(r"(?:^|[\\/])\.sutra(?:[\\/]|$)")


def _norm(p: str) -> str:
    if p.startswith(("\\\\", "//")):  # network path: never touch the network to resolve it
        return os.path.normcase(os.path.abspath(p))
    return os.path.normcase(os.path.realpath(os.path.abspath(p)))


def _inside(full: str, base: str) -> bool:
    """Both already normalised."""
    return full == base or full.startswith(base.rstrip("\\/") + os.sep)


def _git_bash_to_windows(p: str) -> str:
    """`/c/x` or `/cygdrive/c/x` (Git Bash, MSYS) → `C:/x`, on Windows only."""
    if os.name != "nt":
        return p
    m = re.match(r"^(?:/cygdrive)?/([A-Za-z])(/.*)?$", p)
    return f"{m.group(1).upper()}:{m.group(2) or '/'}" if m else p


# ------------------------------------------------------------------ shell tokens
@dataclass
class Tok:
    text: str
    kind: str = "word"  # word | sep | open | close | redir_out | redir_in
    quoted: bool = False
    literal: bool = False  # only single-quoted content: no variable expansion
    lead_quoted: bool = False  # starts with a quote (so `"X=1"` is not an assignment)


def split_heredocs(cmd: str) -> tuple[str, list[tuple[str, str]]]:
    """The command without its heredoc bodies (bash `<<EOF`) and PowerShell here-strings (`@'...'@`), which are
    data, and the bodies: (the line that opened it, the body)."""
    lines = cmd.replace("\r\n", "\n").split("\n")
    bodies: list[tuple[str, str]] = []
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        ends = [m.group(2) for m in re.finditer(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][\w-]*)\1", line)]
        stripped = line.rstrip()
        if stripped.endswith(("@'", '@"')):
            q = stripped[-1]
            out[-1] = stripped[:-2] + q + q  # the here-string becomes an empty string
            ends.append(q + "@")
        for end in ends:
            here = end in ("'@", '"@')
            start = i
            while i < len(lines) and not (lines[i].lstrip().startswith(end) if here else lines[i].strip() == end):
                i += 1
            bodies.append((line, "\n".join(lines[start:i])))
            if i < len(lines):
                out.append(lines[i].lstrip()[2:] if here else "")
                i += 1
    return "\n".join(out), bodies


def tokenize(command: str) -> list[Tok]:
    """Quote-aware tokens and separators for bash or PowerShell. Backslashes are literal
    (Windows paths); `\\"` inside double quotes is an escaped quote."""
    return tokenize_stripped(split_heredocs(command)[0])


def tokenize_stripped(s: str) -> list[Tok]:
    """`tokenize` for text whose heredoc bodies are already gone."""
    s = re.sub(r"[\\`]\n", " ", s)  # line continuations
    toks: list[Tok] = []
    cur: list[str] = []
    quoted = False
    literal_only = True
    has_text = False
    lead = False

    def flush() -> None:
        nonlocal cur, quoted, literal_only, has_text, lead
        if has_text:
            toks.append(Tok("".join(cur), quoted=quoted, literal=quoted and literal_only, lead_quoted=lead))
        cur, quoted, literal_only, has_text, lead = [], False, True, False, False

    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c in "'\"" and not has_text:
            lead = True
        if c == "'":
            j = s.find("'", i + 1)
            j = n if j < 0 else j
            cur.append(s[i + 1:j])
            quoted, has_text = True, True
            i = j + 1
            continue
        if c == '"':
            j = i + 1
            buf = []
            while j < n and s[j] != '"':
                if s[j] in "\\`" and j + 1 < n and s[j + 1] == '"':
                    buf.append('"')
                    j += 2
                    continue
                buf.append(s[j])
                j += 1
            cur.append("".join(buf))
            quoted, has_text, literal_only = True, True, False
            i = j + 1
            continue
        if c in " \t":
            flush()
            i += 1
            continue
        if c == "#" and not has_text:
            while i < n and s[i] != "\n":
                i += 1
            continue
        if c in "\n;":
            flush()
            toks.append(Tok(c, "sep"))
            i += 1
            continue
        if c == "|":
            flush()
            i += 2 if s.startswith("||", i) else 1
            toks.append(Tok("|", "sep"))
            continue
        if c == ">" or (c == "&" and s.startswith("&>", i)):
            # fd prefix such as 2> or *> belongs to the operator
            if has_text and not quoted and re.fullmatch(r"[0-9*]", "".join(cur)):
                cur, has_text = [], False
            flush()
            i += 2 if c == "&" else 1
            if i < n and s[i] in ">|":
                i += 1
            if i < n and s[i] == "&":  # 2>&1, >&2: a duplicated descriptor, no file
                i += 1
                while i < n and s[i] not in " \t\n;|&)":
                    i += 1
                continue
            toks.append(Tok(">", "redir_out"))
            continue
        if c == "<":
            flush()
            while i < n and s[i] == "<":
                i += 1
            if i < n and s[i] == "-":
                i += 1
            toks.append(Tok("<", "redir_in"))
            continue
        if c == "&":
            flush()
            i += 2 if s.startswith("&&", i) else 1
            toks.append(Tok("&", "sep"))
            continue
        if c in "()" and not has_text:
            toks.append(Tok(c, "open" if c == "(" else "close"))
            i += 1
            continue
        if c == ")" and has_text and "(" not in "".join(cur):
            flush()
            toks.append(Tok(c, "close"))
            i += 1
            continue
        if c in "{}" and not has_text and (i + 1 >= n or s[i + 1] in " \t\n;"):
            toks.append(Tok(c, "sep"))
            i += 1
            continue
        cur.append(c)
        has_text = True
        i += 1
    flush()
    return toks


# ------------------------------------------------------------------ write positions
# Commands whose every positional argument is written, created or removed.
ALL_WRITE = {
    "rm", "rmdir", "del", "erase", "rd", "ri", "remove-item", "mkdir", "md", "touch", "unlink", "shred",
    "truncate", "mkfifo", "ni", "new-item", "mv", "move", "mi", "move-item", "ren", "rename", "rni",
    "rename-item", "tee", "tee-object", "set-content", "add-content", "ac", "clear-content", "clc",
    "out-file", "export-csv", "export-clixml", "start-transcript",
}
# Commands whose last positional argument is the destination.
LAST_WRITE = {"cp", "copy", "cpi", "copy-item", "install", "rsync", "scp", "ln", "xcopy"}
# Commands whose first positional argument is not a path (mode, owner).
SKIP_FIRST = {"chmod", "chown", "chgrp"}
# Windows tools whose `/x` arguments are switches, not paths.
CMD_SWITCH_TOOLS = {"del", "erase", "rd", "rmdir", "md", "mkdir", "copy", "move", "xcopy", "robocopy", "ren", "dir",
                    "type", "findstr", "where", "tasklist", "taskkill", "attrib"}
PS_WRITE_PARAMS = {"path", "literalpath", "filepath", "destination", "destinationpath", "outfile",
                   "redirectstandardoutput", "redirectstandarderror"}
PS_VALUE_PARAMS = PS_WRITE_PARAMS | {
    "itemtype", "value", "encoding", "erroraction", "warningaction", "name", "newname", "type", "filter", "include",
    "exclude", "depth", "inputobject", "width", "delimiter", "target", "credential", "argumentlist",
    "workingdirectory", "redirectstandardinput", "windowstyle", "outvariable", "errorvariable", "totalcount", "tail",
    "first", "last", "method", "uri", "body", "headers", "contenttype", "timeoutsec", "id", "processname",
    "algorithm", "pattern", "property", "expandproperty", "format", "seconds", "milliseconds", "class",
    "namespace", "computername", "verb",
}
POSIX_VALUE_FLAGS: dict[str, set[str]] = {
    "cp": {"-t", "--target-directory", "-S", "--suffix"},
    "install": {"-m", "-o", "-g", "-t", "--target-directory"},
    "truncate": {"-s", "--size", "-r", "--reference"},
    "mkdir": {"-m", "--mode"},
    "touch": {"-d", "-t", "-r", "--date", "--reference"},
    "rsync": {"-e", "--rsh", "--exclude", "--include"},
    "scp": {"-P", "-i", "-o", "-F", "-c", "-l"},
    "sed": {"-e", "-f", "--expression", "--file"},
    "perl": {"-e", "-E"},
    "curl": {"-o", "--output", "-d", "--data", "--data-binary", "-H", "--header", "-X", "--request", "-u", "-w",
             "--write-out", "-A", "-e", "-F", "--form", "-m", "--max-time", "-T", "--upload-file", "-b", "--cookie",
             "-c", "--cookie-jar", "--data-raw", "--data-ascii", "--data-urlencode", "--json", "--form-string", "--user",
             "--user-agent", "--referer", "--retry", "--retry-delay", "--connect-timeout", "-K", "--config", "-x",
             "--proxy", "--cacert", "--cert", "--key", "--resolve"},
    "wget": {"-O", "--output-document", "-P", "--directory-prefix", "-o", "-a", "--header"},
    "tar": {"-f", "--file", "-C", "--directory", "--exclude"},
    "unzip": {"-d", "-x"},
}
RECORD_FLAGS: dict[str, set[str]] = {  # value flags whose value is written
    "cp": {"-t", "--target-directory"}, "install": {"-t", "--target-directory"},
    "curl": {"-o", "--output"}, "wget": {"-O", "--output-document", "-P", "--directory-prefix", "-o", "-a"},
    "unzip": {"-d"},
}
CD_COMMANDS = {"cd", "chdir", "pushd", "set-location", "sl", "push-location"}
POP_COMMANDS = {"popd", "pop-location"}
PREFIX_WORDS = {"if", "then", "do", "else", "elif", "while", "until", "time", "nohup", "sudo", "command", "exec", "!",
                "env", "try", "foreach", "for", "function", "xargs"}


STOP_RIGHT = "Stop a program you started by its PID"  # marks a refusal that only says how to stop a process
KILL_HINT = (f"{STOP_RIGHT} (`kill $!`, `Stop-Process -Id 1234`), or all whose command line "
              "has your folder's full path (`Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like "
              "'*<your folder>*' } | ForEach-Object { Stop-Process -Id $_.ProcessId }`, or `pkill -f <your folder>`). "
              "Everything you start is stopped at the end of your turn anyway")
BROAD_KILL = ("stopping processes found by name, port or pattern is not allowed (it can stop Sutra or the user's "
              f"programs). {KILL_HINT}")


def _not_yours(pid: str) -> str:
    return (f"process {pid} was not started by you in this turn, so it may be the user's or another unit's and must "
            f"stay open. {KILL_HINT}")


def _unknown_pid(target: str) -> str:
    return (f"Sutra can't tell which process `{target}` is. Look the PID up in one command, then stop it by that "
            f"number in the next. {KILL_HINT}")


POSIX_SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
POWERSHELLS = {"powershell", "pwsh"}


def nested_script(cmd: str, args: list[str]) -> str | None:
    """The script in `bash -c "..."`, `powershell -Command ...`, `cmd /c ...` or `eval ...`, or None."""
    if cmd == "eval":
        return " ".join(args)
    if cmd in POSIX_SHELLS:
        i = next((i for i, a in enumerate(args) if re.fullmatch(r"-[a-z]*c[a-z]*", a)), None)
        return args[i + 1] if i is not None and i + 1 < len(args) else None
    if cmd in POWERSHELLS:
        i = next((i for i, a in enumerate(args) if len(a) > 1 and "-command".startswith(a.lower())), None)
        if i is None and args and not args[0].startswith("-"):
            i = -1  # the command is the first argument
        return " ".join(args[i + 1:]) if i is not None else None
    if cmd == "cmd":
        i = next((i for i, a in enumerate(args) if re.fullmatch(r"//?[ck]", a, re.I)), None)
        return " ".join(args[i + 1:]) if i is not None else None
    return None


def broad_kill(cmd: str, raw_args: list[str], piped: bool) -> bool:  # raw_args: the whole simple command
    """True for a process kill aimed at processes *found* by name, port, filter or pipeline, rather than one
    PID the unit started: `taskkill /IM`, `pkill`, `killall`, `Stop-Process -Name`, `... | Stop-Process`,
    `Stop-Process -Id $_.OwningProcess`, `$_.Kill()`, `kill -1`/`kill 0`, `xargs kill`, `fuser -k`,
    `wmic process ... delete`. `kill $!`, `kill 1234`, `Stop-Process -Id $p.Id`, `taskkill /PID n` stay allowed."""
    low = [a.lower() for a in raw_args]
    found = any("$_" in a or "owningprocess" in a or ".processid" in a for a in low)
    if cmd.endswith(".kill()") and (piped or "$_" in low[0]):
        return True
    if cmd in ("pkill", "killall"):
        return True
    if cmd == "taskkill":
        return any(a.lstrip("/") in ("im", "fi") for a in low if a.startswith("/"))
    if cmd in ("stop-process", "spps"):
        return piped or found or any(re.fullmatch(r"-(?:processname|name|nam|na|n):?", a) for a in low)
    if cmd == "kill":  # `kill -1` / `kill 0` signal every process / the whole group
        if any(re.fullmatch(r"-(?:processname|name):?", a) for a in low):  # PowerShell's kill is Stop-Process
            return True
        # `kill -1` / `kill -9 -1`, but not the signal in `kill -1 4242`
        return piped or found or "0" in low[1:] or low[1:] == ["-1"] or "-1" in low[2:]
    if cmd == "xargs":
        return any(a in ("kill", "taskkill", "stop-process", "pkill") for a in low)
    if cmd == "fuser":
        return any(a.startswith("-") and "k" in a for a in low)
    if cmd == "wmic":
        return "process" in low and any(a in ("delete", "terminate", "call") for a in low)
    return False


def kill_targets(cmd: str, args: list[str]) -> list[str] | None:
    """The processes a kill names (a PID, or a variable that holds one), or None if the command isn't a kill.
    Kills of processes found by name or pattern are `broad_kill`'s."""
    low = [a.lower() for a in args]
    if m := re.fullmatch(r"(.*)\.kill\((?:\$true)?\)", cmd):
        return [m.group(1) or "(...)"]
    if cmd == "taskkill":
        return [args[i + 1] for i, a in enumerate(low[:-1]) if a.lstrip("/-") == "pid"]
    if cmd not in ("kill", "stop-process", "spps"):
        return None
    if cmd == "kill" and any(a in ("-l", "-L", "-0") for a in args):  # lists signals, or only asks if it's alive
        return []
    out: list[str] = []
    i = 0
    while i < len(args):
        a, param = args[i], _ps_param(args[i])
        if param in ("id", "inputobject"):
            out += args[i + 1:i + 2]
            i += 2
        elif param is not None or a in ("-s", "-n"):
            i += 2
        elif a.startswith("-") and not (cmd == "kill" and i and re.fullmatch(r"-(?:\d+|\$.+)", a)):
            i += 1
        else:
            out.append(a.lstrip("-"))  # `kill -9 -1234`: a process group
            i += 1
    return [t for a in out for t in a.split(",") if t] or ["(none given)"]


def command_name(word: str) -> str:
    base = re.split(r"[\\/]", word)[-1].lower()
    for ext in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        if base.endswith(ext):
            return base[: -len(ext)]
    return base


def _ps_param(tok: str) -> str | None:
    """`-Destination` / `-dest:` → the PowerShell parameter it names, if it's one we know."""
    if not re.fullmatch(r"-[A-Za-z][A-Za-z0-9]*:?", tok):
        return None
    key = tok[1:].rstrip(":").lower()
    if key in PS_VALUE_PARAMS:
        return key
    if len(key) >= 3:
        hits = [p for p in PS_VALUE_PARAMS if p.startswith(key)]
        if len(hits) == 1:
            return hits[0]
    return None


def write_targets(cmd: str, args: list[str]) -> list[str]:
    """The arguments of one simple command that it writes to, creates or removes."""
    posix_values = POSIX_VALUE_FLAGS.get(cmd, set())
    record = RECORD_FLAGS.get(cmd, set())
    positionals: list[str] = []
    params: dict[str, str] = {}
    flags: list[str] = []
    out: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("--") and "=" in a:
            name, value = a.split("=", 1)
            flags.append(name)
            if name in record:
                out.append(value)
            elif cmd == "dd":
                pass
            params[name] = value
            i += 1
            continue
        if cmd == "dd" and a.startswith("of="):
            out.append(a[3:])
            i += 1
            continue
        if a in posix_values:
            if i + 1 < len(args):
                params[a] = args[i + 1]
                if a in record:
                    out.append(args[i + 1])
            flags.append(a)
            i += 2
            continue
        ps = _ps_param(a) if a.startswith("-") else None
        if ps is not None:
            if i + 1 < len(args):
                params[ps] = args[i + 1]
            i += 2
            continue
        if a.startswith("-") and len(a) > 1:
            flags.append(a)
            i += 1
            continue
        if cmd in CMD_SWITCH_TOOLS and re.fullmatch(r"/[A-Za-z?][A-Za-z0-9:+-]{0,11}", a):
            i += 1
            continue
        positionals.append(a)
        i += 1

    if cmd in ALL_WRITE:
        out += positionals
        out += [params[p] for p in ("path", "literalpath", "filepath", "destination") if p in params]
    elif cmd in LAST_WRITE:
        if "destination" in params:
            out.append(params["destination"])
        elif positionals and not any(f in record for f in flags):
            out.append(positionals[-1])
    elif cmd == "robocopy":
        out += positionals[1:2]
    elif cmd in SKIP_FIRST:
        out += positionals[1:]
    elif cmd in ("sed", "perl"):
        if any(f.startswith("-i") or f == "--in-place" for f in flags) or any(
                a.startswith("-i") for a in args if a.startswith("-") and not a.startswith("--")):
            has_script = any(f in ("-e", "-f", "--expression", "--file", "-E") for f in flags)
            out += positionals if has_script else positionals[1:]
    elif cmd == "tar":
        cluster = "".join(f.lstrip("-") for f in flags if not f.startswith("--"))
        if positionals and re.fullmatch(r"[A-Za-z]+", positionals[0]) and not flags:
            cluster = positionals[0]  # `tar czf out.tgz dir`
        if "c" in cluster or "--create" in flags:
            if "-f" in params:
                out.append(params["-f"])
            elif "--file" in params:
                out.append(params["--file"])
        if "x" in cluster or "--extract" in flags:
            out.append(params.get("-C") or params.get("--directory") or ".")
    elif cmd == "git" and positionals[:1] == ["clone"] and len(positionals) >= 3:
        out.append(positionals[2])
    elif cmd in ("expand-archive", "compress-archive"):
        if "destinationpath" in params:
            out.append(params["destinationpath"])
        elif len(positionals) >= 2:
            out.append(positionals[1])
    elif cmd in ("invoke-webrequest", "iwr", "invoke-restmethod", "irm"):
        if "outfile" in params:
            out.append(params["outfile"])
    elif cmd == "start-process":
        out += [params[p] for p in ("redirectstandardoutput", "redirectstandarderror") if p in params]
    return out


# ------------------------------------------------------------------ the sandbox
@dataclass
class Sandbox:
    """One session's rules: the project workspace, where the unit may write, and the home directory."""

    root: str
    write_roots: tuple[str, ...] = ()
    home: str = field(default_factory=lambda: os.path.expanduser("~"))
    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    processes: Any = None  # what belongs to this call (`runner.procs.CallProcesses`); None: PIDs aren't checked

    def __post_init__(self) -> None:
        self.msys = False  # whether the command runs in Git Bash, which counts processes its own way
        self._root = _norm(self.root)
        self._state = _norm(os.path.join(self.root, STATE_DIR))
        self._inputs = _norm(os.path.join(self.root, INPUTS_DIR))
        roots = self.write_roots or (self.root,)
        self._writable = [_norm(r if os.path.isabs(r) else os.path.join(self.root, r)) for r in roots]
        self._secrets = [_norm(os.path.join(self.home, p)) for p in SECRET_HOME_PATHS]
        appdata = self._env("APPDATA")
        if appdata:
            self._secrets += [_norm(os.path.join(appdata, p)) for p in ("gh", "GitHub CLI")]

    def _env(self, name: str) -> str | None:
        if name in self.env:
            return self.env[name]
        if os.name == "nt":
            for k, v in self.env.items():
                if k.upper() == name.upper():
                    return v
        return None

    # -------------------------------------------------- paths
    def resolve(self, raw: str, cwd: str | None) -> str | None:
        """Normalised absolute path, or None when it can't be known (relative to an unknown cwd)."""
        p = raw.strip()
        if not p or "\0" in p:
            return None
        if p == "~" or p.startswith(("~/", "~\\")):
            p = self.home + p[1:]
        p = _git_bash_to_windows(p)
        if not os.path.isabs(p):
            if cwd is None:
                return None
            p = os.path.join(cwd, p)  # also gives `\x` the cwd's drive on Windows
        try:
            return _norm(p)
        except (OSError, ValueError):
            return None

    def check_path(self, raw: str, mode: str, cwd: str | None) -> str | None:
        """Reason to block reading (`mode="read"`) or writing (`"write"`) this path, else None."""
        if not raw or raw.lower() in SINKS:
            return None
        if "://" in raw:
            return None
        full = self.resolve(raw, cwd)
        if full is None:
            return f"{raw} is inside .sutra/, which is reserved for Sutra" if _STATE_TEXT.search(raw) else None
        if _inside(full, self._state):
            return f"{raw} is inside .sutra/, which is reserved for Sutra"
        if mode == "read":
            if any(_inside(full, s) for s in self._secrets):
                return f"{raw} is a credentials store, which units may not read"
            return None
        if _inside(full, self._inputs):
            return f"{raw} is in inputs/, the user's attachments: read them, but write your own files elsewhere"
        if any(_inside(full, w) for w in self._writable):
            return None
        if _inside(full, self._root):
            return f"{raw} is outside your folder, so you may read it but not write to it"
        if re.match(r"/(?:var/)?tmp(?:/|$)", raw):
            scratch = os.path.join(self.write_roots[0] if self.write_roots else self.root, SCRATCH_DIR)
            return f"{raw} is shared by every program on this computer. Use your scratch folder: {scratch.replace(os.sep, '/')}"
        return f"{raw} is outside the workspace, so you may read it but not write to it"

    # -------------------------------------------------- shell
    def _expand(self, tok: Tok, vars_: dict[str, str], cwd: str | None) -> str | None:
        """The token with variables replaced, or None if something in it can't be known."""
        text = tok.text
        if tok.literal:
            return text
        if "$(" in text or "`" in text:
            return None

        def lookup(name: str) -> str | None:
            low = name.lower()
            if low.startswith("env:"):
                name, low = name[4:], low[4:]
            if name in vars_:
                return vars_[name]
            for k, v in vars_.items():
                if k.lower() == low:
                    return v
            if low in ("home", "userprofile"):
                return self.home
            if low == "pwd":
                return cwd
            if low == "null":
                return "$null"
            return self._env(name)

        unknown = False

        def sub(m: re.Match) -> str:
            nonlocal unknown
            name = m.group(1) or m.group(2) or m.group(3)
            v = lookup(name)
            if v is None:
                unknown = True
                return ""
            return v

        text = re.sub(r"\$\{([^}]+)\}|\$((?:env:)?[A-Za-z_][A-Za-z0-9_]*)|%([A-Za-z_][A-Za-z0-9_]*)%", sub, text)
        if unknown or re.search(r"\$[^\s]", text):
            return None
        if text == "~" or text.startswith(("~/", "~\\")):
            text = self.home + text[1:]
        return text

    def check_command(self, command: str, cwd: str | None) -> str | None:
        """Best-effort check of a shell command string (Q22). See the module docstring."""
        return self._check_script(command, cwd, {}, set()) if command else None

    def _check_script(self, command: str, cwd: str | None, vars_: dict[str, str], started: set[str]) -> str | None:
        """`vars_`: variables whose value is known. `started`: variables that hold a process the command started."""
        toks = tokenize(command)
        pipeline: list[Tok] = []  # the current pipeline so far, its `Where-Object { }` blocks included
        cwd_stack: list[str | None] = []
        dir_stack: list[str | None] = []
        seg: list[Tok] = []
        piped = False  # the current segment reads a pipeline
        for tok in [*toks, Tok("", "sep")]:
            if tok.kind in ("sep", "open", "close"):
                if seg:
                    reason, cwd = self._check_segment(seg, vars_, cwd, dir_stack, started, piped=piped,
                                                      pipeline=pipeline, cut=tok.kind == "open")
                    if reason:
                        return reason
                    seg = []
                piped = tok.kind == "sep" and tok.text == "|"
                if tok.kind == "sep" and (tok.text in "\n;&" or tok.text == "{" and not (
                        pipeline and pipeline[-1].text.lower() in ("where-object", "where", "?", "foreach-object",
                                                                   "foreach", "%"))):
                    pipeline = []
                else:
                    pipeline.append(tok)
                if tok.kind == "open":
                    cwd_stack.append(cwd)
                elif tok.kind == "close" and cwd_stack:
                    cwd = cwd_stack.pop()
                continue
            seg.append(tok)
            pipeline.append(tok)
        return None

    # -------------------------------------------------- stopping programs
    def _check_kill(self, cmd: str, words: list[tuple[Tok, str | None]], started: set[str], *, piped: bool,
                    pipeline: list[Tok], cut: bool, vars_: dict[str, str], cwd: str | None) -> str | None:
        """An agent may stop what belongs to its own call, named by PID or found by its own folder's path."""
        texts = [t.text for t, _ in words]
        if broad_kill(cmd, texts, piped):
            if piped and len(pipeline) > 2 and pipeline[2] is words[0][0] and self._started(pipeline[0].text, started):
                return None  # `$p | Stop-Process`
            return None if self._finds_only_own(cmd, pipeline, vars_, cwd) else BROAD_KILL
        targets = kill_targets(cmd, texts[1:])
        if targets is None or self.processes is None:
            return None
        if cut:  # `Stop-Process -Id (Get-Process ...).Id`
            return _unknown_pid("(...)")
        values = {t.text: v for t, v in words if v is not None}
        for target in targets:
            if target == "$!" or re.fullmatch(r"%[\d+%-]*", target) or self._started(target, started):
                continue
            pid = values.get(target, target)
            if not pid.isdigit():
                return _unknown_pid(target)
            # Git Bash's own `kill` counts processes its own way; taskkill and `kill -W` take Windows PIDs.
            msys = cmd == "kill" and self.msys and not {"-W", "-f"} & set(texts)
            try:
                owned = self.processes.owns(int(pid), msys=msys)
                if owned is False and not msys:
                    owned = self.processes.left_open(int(pid), list(self.write_roots))
            except Exception:  # noqa: BLE001 - not known to be the agent's: leave it alone
                owned = False
            if owned is False:
                return _not_yours(pid)
        return None

    @staticmethod
    def _started(target: str, started: set[str]) -> bool:
        m = re.match(r"\$\{?(\w+)\}?(?:\.id)?$", target, re.I)
        return bool(m and m.group(1).lower() in started)

    def _finds_only_own(self, cmd: str, pipeline: list[Tok], vars_: dict[str, str], cwd: str | None) -> bool:
        """True for a kill of processes whose command line has the unit's own folder in it, if all of those belong
        to this call: the user may have a file from the folder open in their editor."""
        if self.processes is None:
            return False
        text = " ".join(self._expand(t, vars_, cwd) or t.text for t in pipeline if t.kind == "word")
        plain = re.sub(r"[\\/]+", "/", text).lower()
        roots = {re.sub(r"[\\/]+", "/", r).lower() for r in (*self.write_roots, *self._writable)}
        folder = next((r for r in roots if r in plain), None)
        if folder is None or any("|" in t.text for t in pipeline if t.kind == "word"):
            return False
        if cmd == "pkill":
            if not any(re.fullmatch(r"-\w*f|--full", t.text) for t in pipeline):
                return False
        elif not re.search(r"commandline\W+(?:-c?i?(?:like|match)\b|contains\()", plain) or re.search(
                r"-(?:or|not\w*|c?ne|xor)\b|!|parent", plain.replace(folder, "")):
            return False
        try:
            return not self.processes.strangers(folder)
        except Exception:  # noqa: BLE001 - not known to be the agent's: leave them alone
            return False

    def _check_segment(self, seg: list[Tok], vars_: dict[str, str], cwd: str | None, dir_stack: list[str | None],
                       started: set[str], *, piped: bool = False, pipeline: list[Tok],
                       cut: bool = False) -> tuple[str | None, str | None]:
        words: list[tuple[Tok, str | None]] = []
        writes: list[str | None] = []
        reads: list[str | None] = []
        i = 0
        while i < len(seg):
            t = seg[i]
            if t.kind in ("redir_out", "redir_in"):
                if i + 1 < len(seg) and seg[i + 1].kind == "word":
                    target = self._expand(seg[i + 1], vars_, cwd)
                    (writes if t.kind == "redir_out" else reads).append(target)
                    i += 2
                else:
                    i += 1
                continue
            words.append((t, self._expand(t, vars_, cwd)))
            i += 1

        # assignments: bash `NAME=value ...`, PowerShell `$name = value` / `$name = <command>`
        while words and not words[0][0].lead_quoted and re.fullmatch(r"[A-Za-z_]\w*=.*", words[0][0].text, re.S):
            name, _, value = words[0][0].text.partition("=")
            (started.add if value == "$!" or self._started(value, started) else started.discard)(name.lower())
            expanded = self._expand(Tok(value), vars_, cwd)
            if expanded is not None:
                vars_[name] = expanded
            else:
                vars_.pop(name, None)
            words = words[1:]
        if len(words) >= 3 and re.fullmatch(r"\$[A-Za-z_][\w:]*", words[0][0].text) and words[1][0].text in ("=", "+="):
            name = words[0][0].text[1:]
            if words[2][0].text.lower() in ("start-process", "saps", "start") or self._started(
                    words[2][0].text, started) or re.match(r"\[(?:system\.)?diagnostics\.process\]::start\b",
                                                           words[2][0].text, re.I):
                started.add(name.lower())
            else:
                started.discard(name.lower())
            if words[1][0].text == "=" and len(words) == 3 and words[2][1] is not None:
                vars_[name] = words[2][1]
            else:
                vars_.pop(name, None)
            words = words[2:]
        while words and words[0][0].text.lower() in PREFIX_WORDS:
            words = words[1:]
            while words and re.fullmatch(r"[A-Za-z_]\w*=.*", words[0][0].text, re.S):
                words = words[1:]

        for target in writes:
            if target is not None:
                reason = self.check_path(_glob_base(target), "write", cwd)
                if reason:
                    return reason, cwd
        for target in reads:
            if target is not None and (reason := self.check_path(target, "read", cwd)):
                return reason, cwd
        if not words:
            return None, cwd

        cmd = command_name(words[0][1] or words[0][0].text)
        args = [w for _, w in words[1:]]
        if reason := self._check_kill(cmd, words, started, piped=piped, pipeline=pipeline, cut=cut, vars_=vars_, cwd=cwd):
            return reason, cwd
        script = nested_script(cmd, [v if v is not None else t.text for t, v in words[1:]])
        if script and (reason := self._check_script(script, cwd, dict(vars_), set(started))):
            return reason, cwd
        if cmd in CD_COMMANDS:
            dests = [a for a in args if a is None or not (a.startswith("-") or a.lower() == "/d")]
            if cmd in ("pushd", "push-location"):
                dir_stack.append(cwd)
            if not dests:
                return None, self.home if not args else cwd
            dest = dests[0]
            return None, (self.resolve(dest, cwd) if dest is not None else None)
        if cmd in POP_COMMANDS:
            return None, (dir_stack.pop() if dir_stack else cwd)

        known = [a for a in args if a is not None]
        if len(known) == len(args):
            targets = write_targets(cmd, known)
        else:  # keep positions: an unknown argument is skipped, never guessed
            targets = [a for a in write_targets(cmd, [a if a is not None else "\0" for a in args]) if a != "\0"]
        for target in targets:
            reason = self.check_path(_glob_base(target), "write", cwd)
            if reason:
                return reason, cwd
        patterns = _pattern_positions(cmd, [w for _, w in words])
        for i, (tok, value) in enumerate(words):
            if i in patterns:  # a name or path pattern to match or exclude, not a file being read
                continue
            if value is None:
                if _STATE_TEXT.search(tok.text):
                    return "the command touches .sutra/, which is reserved for Sutra", cwd
                continue
            if _path_shaped(value) and (reason := self.check_path(value, "read", cwd)):
                return reason, cwd
        return None, cwd

    # -------------------------------------------------- tool calls
    def check_tool_call(self, tool_name: str, tool_input: dict[str, Any] | None, cwd: str | None = None) -> str | None:
        """Reason to block this tool call, or None to let it through."""
        tool_input = tool_input or {}
        cwd = cwd or self.root
        for table, mode in ((WRITE_TOOLS, "write"), (READ_TOOLS, "read")):
            keys = table.get(tool_name)
            if keys:
                for k in keys:
                    v = tool_input.get(k)
                    if isinstance(v, str) and (reason := self.check_path(v, mode, cwd)):
                        return reason
                return None
        if tool_name in SHELL_TOOLS:
            self.msys = os.name == "nt" and tool_name == "Bash"
            return self.check_command(str(tool_input.get("command") or ""), cwd)
        return None


def _glob_base(path: str) -> str:
    """`out/*.txt` → `out`: a glob is checked at the folder it expands in."""
    m = re.search(r"[*?\[]", path)
    if not m:
        return path
    head = path[: m.start()]
    cut = max(head.rfind("/"), head.rfind("\\"))
    return head[:cut] if cut > 0 else (head[:cut + 1] if cut == 0 else ".")


def _path_shaped(value: str) -> bool:
    return bool(value) and not value.startswith("-") and (
        "/" in value or "\\" in value or value.startswith((".", "~")) or bool(re.match(r"^[A-Za-z]:", value)))


# ------------------------------------------------------------------ module-level API (kept for callers)
def _sandbox(root: str, write_roots: Iterable[str] | None, home: str | None, env: Mapping[str, str] | None) -> Sandbox:
    kw: dict[str, Any] = {}
    if home is not None:
        kw["home"] = home
    if env is not None:
        kw["env"] = env
    return Sandbox(root, tuple(write_roots or ()), **kw)


def check_tool_call(tool_name: str, tool_input: dict[str, Any] | None, root: str, *, cwd: str | None = None,
                    write_roots: Iterable[str] | None = None, home: str | None = None,
                    env: Mapping[str, str] | None = None) -> str | None:
    """Reason to block this tool call, or None. `write_roots` defaults to the whole workspace."""
    return _sandbox(root, write_roots, home, env).check_tool_call(tool_name, tool_input, cwd)


def check_command(command: str, root: str, *, cwd: str | None = None, write_roots: Iterable[str] | None = None,
                  home: str | None = None, env: Mapping[str, str] | None = None) -> str | None:
    return _sandbox(root, write_roots, home, env).check_command(command, cwd or root)


def check_path(path: str, root: str, *, mode: str = "write", cwd: str | None = None,
               write_roots: Iterable[str] | None = None) -> str | None:
    return _sandbox(root, write_roots, None, None).check_path(path, mode, cwd or root)


def is_inside(path: str, root: str, *, cwd: str | None = None) -> bool:
    """True if `path` (relative to cwd, default root) resolves inside `root`."""
    full = path if os.path.isabs(path) else os.path.join(cwd or root, path)
    return _inside(_norm(full), _norm(root))


__all__ = ["HOOK_MATCHER", "SCRATCH_DIR", "Sandbox", "check_tool_call", "check_command", "check_path", "is_inside",
           "nested_script", "split_heredocs", "tokenize", "tokenize_stripped", "write_targets"]


# Options whose next word is a pattern (find's tests, grep/rg globs), not a path the command reads.
_FIND_PATTERN_OPTS = {"-path", "-ipath", "-wholename", "-iwholename", "-name", "-iname", "-regex", "-iregex",
                      "-lname", "-ilname"}
_GLOB_OPTS = {"--exclude", "--exclude-dir", "--include", "-g", "--glob", "--iglob"}


def _pattern_positions(cmd: str, values: list[str | None]) -> set[int]:
    """Indexes (into the command's words, the command itself at 0) of match or exclude patterns."""
    out: set[int] = set()
    for i, v in enumerate(values):
        if v is None:
            continue
        if cmd == "find" and v in _FIND_PATTERN_OPTS and i + 1 < len(values):
            out.add(i + 1)
        elif cmd in ("grep", "egrep", "rg") and v in _GLOB_OPTS and i + 1 < len(values):
            out.add(i + 1)
        elif cmd in ("grep", "egrep", "rg") and any(v.startswith(o + "=") for o in _GLOB_OPTS if o.startswith("--")):
            out.add(i)
    return out
