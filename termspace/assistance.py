"""Bounded, offline completion and SmartFix for simple shell commands."""

import os
import re
import stat
from collections import Counter
from dataclasses import dataclass
from time import monotonic
from threading import Lock

from . import model

LIMIT = 4096
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+@-]{0,79}\Z")
SENSITIVE = re.compile(
    r"(?i)(pass(?:word|phrase|wd)?|token|secret|credential|api[-_]?key|private[-_]?key|"
    r"authorization|bearer|cookie|login|access[-_]?key|://|\.env(?:\W|$)|\.ssh(?:\W|$)|"
    r"\.gnupg(?:\W|$)|\.aws(?:\W|$)|\.npmrc|\.netrc|id_(?:rsa|ed25519|ecdsa|dsa)|"
    r"\.(?:pem|key|p12)(?:\W|$)|[a-z0-9_+/=-]{32,}|"
    r"(?:^| )[a-z_][a-z0-9_]*=|(?:^| )[^ :/@]+:[^ /:]+(?: |$))"
)
OPERATORS = frozenset(";&|<>`$!(){}*?[]#")
BLOCKED = frozenset({"rm", "rmdir", "sudo", "doas", "su", "chmod", "chown", "dd", "mkfs", "shutdown",
                     "reboot", "poweroff", "halt", "wipefs", "shred", "eval", "exec", "source", "env",
                     "kill", "pkill", "killall", "suedit", "sudoedit", "passwd", "sshpass", "xargs", "command",
                     "builtin", "nohup", "timeout", "nice", "chrt", "ionice", "runuser", "setpriv"})
DANGEROUS = frozenset({"--force", "--force-with-lease", "--hard", "--delete", "--recursive", "-rf", "-fr",
                       "prune", "delete", "wipe", "reset", "purge", "uninstall"})
KEYWORDS = frozenset("if then elif else fi time for while until do done in case esac select function coproc".split())
# Declarative options only. These never invoke a completion function or inspect application state.
CONTEXT = {
    ("git",): "add bisect branch checkout clone commit diff fetch log merge pull push rebase remote restore show status switch tag",
    ("git", "remote"): "get-url show",
    ("docker",): "build compose container exec image images info inspect logs network ps pull run version volume",
    ("docker", "compose"): "build config down exec logs ls ps pull run start stop up version",
    ("docker", "container"): "inspect logs ls port stats top",
    ("docker", "image"): "history inspect ls pull tag",
    ("docker-compose",): "build config down exec logs ps pull run start stop up version",
    ("ros2",): "action bag component daemon doctor interface launch lifecycle node param pkg run service topic",
    ("ros2", "topic"): "bw delay echo hz info list pub type",
    ("ros2", "node"): "info list",
    ("ros2", "service"): "call find list type",
    ("ros2", "action"): "info list send_goal",
    ("ros2", "pkg"): "executables list prefix xml",
    ("colcon",): "build graph info list test test-result version-check",
    ("pip",): "cache check config debug download freeze help index inspect install list show wheel",
    ("apt",): "download edit-sources install list policy search show update upgrade",
    ("apt-get",): "check download install update upgrade",
    ("kubectl",): "api-resources apply config describe explain get logs rollout version",
    ("kubectl", "get"): "deployments namespaces nodes persistentvolumeclaims pods services",
    ("systemctl",): "cat is-active is-enabled list-dependencies list-unit-files list-units reload restart show start status stop",
}
FLAGS = {
    ("git", "status"): "--short --branch --porcelain --untracked-files",
    ("git", "log"): "--all --graph --oneline --stat",
    ("docker", "ps"): "--all --filter --format --latest --no-trunc --quiet --size",
    ("docker", "compose", "up"): "--build --detach --no-build --wait",
    ("ros2", "topic", "list"): "--include-hidden-topics --show-types",
    ("colcon", "build"): "--build-base --event-handlers --install-base --merge-install --packages-select --packages-up-to --symlink-install",
    ("python",): "--version -B -I -m -u",
    ("pip", "list"): "--format --outdated --user",
    ("ls",): "--all --almost-all --color --directory --human-readable --reverse --sort",
    ("ssh",): "-4 -6 -A -C -F -J -L -N -p -v",
    ("systemctl",): "--all --failed --no-pager --user",
    ("kubectl", "get"): "--all-namespaces --namespace --output --watch",
}
PREFERRED = {("docker", "compose"): "up", ("ros2", "topic"): "list", ("ros2", "service"): "list",
             ("ros2", "node"): "list"}
PATH_COMMANDS = frozenset("cat cd head less ls more nano python python3 tail vim nvim wc stat file md5sum sha256sum mkdir rmdir touch".split())
DIRECTORIES = frozenset({"cd", "pushd"})
NO_HELP = frozenset({"ssh", "cd", "pushd", "type", "alias", "read"})
HISTORY = frozenset({"ls", "ls -a", "ls -l", "ls -la", "ls --help", "pwd", "git status", "git diff",
                     "git log", "git branch", "git remote -v", "docker ps", "docker ps -a", "docker images",
                     "docker compose ps", "docker compose ls", "ros2 topic list", "ros2 node list",
                     "ros2 service list", "colcon list", "pip list", "python3 --version", "kubectl version",
                     "systemctl --failed", "apt list"})


@dataclass(frozen=True)
class Word:
    value: str
    start: int
    end: int
    quote: str = ""


@dataclass(frozen=True)
class Candidate:
    text: str
    kind: str


@dataclass(frozen=True)
class Context:
    cwd: str
    home: str
    path: str
    names: frozenset[str]
    history: tuple[str, ...] = ()
    recent_here: str = ""
    path_known: bool = True


def safe(value: str) -> bool:
    return (len(value) <= LIMIT and not any(model.invisible(c) or c in OPERATORS for c in value)
            and not SENSITIVE.search(value))


def words(line: str) -> list[Word]:
    """Recognize simple Bash words without expanding them. Keep replacement offsets."""
    result = []
    position = 0
    while position < len(line):
        if line[position] == " ":
            position += 1
            continue
        start = position
        value = []
        quote = ""
        while position < len(line):
            char = line[position]
            if char == " " and not quote:
                break
            position += 1
            if char == quote:
                quote = ""
            elif char in "'\"" and not quote:
                quote = char
            elif char == "\\" and quote != "'":
                if position == len(line):
                    return []
                if quote != '"' or line[position] in '\\"':
                    char = line[position]
                    position += 1
                value.append(char)
            else:
                value.append(char)
        result.append(Word("".join(value), start, position, quote))
    if not result or result[-1].end < len(line):
        result.append(Word("", len(line), len(line)))
    return result[:64] if len(result) <= 64 else []


def distance(left: str, right: str, limit: int) -> int:
    """Banded optimal string alignment distance, including adjacent swaps."""
    if abs(len(left) - len(right)) > limit:
        return limit + 1
    outside = limit + 1
    before, previous = {}, {col: col for col in range(min(len(right), limit) + 1)}
    for row, char in enumerate(left, 1):
        current = {0: row} if row <= limit else {}
        for col in range(max(1, row - limit), min(len(right), row + limit) + 1):
            current[col] = min(previous.get(col, outside) + 1, current.get(col - 1, outside) + 1,
                               previous.get(col - 1, outside) + (char != right[col - 1]))
            if row > 1 and col > 1 and char == right[col - 2] and left[row - 2] == right[col - 1]:
                current[col] = min(current[col], before.get(col - 2, outside) + 1)
        if min(current.values(), default=outside) > limit:
            return outside
        before, previous = previous, current
    return min(previous.get(len(right), outside), outside)


def safe_name(name: str) -> bool:
    return bool(NAME.fullmatch(name) and safe(name) and name != "termspace_assist")


def available_context(command: str) -> str:
    if re.fullmatch(r"python[23]?(?:\.\d+)?", command):
        return "python"
    if re.fullmatch(r"pip[23]?(?:\.\d+)?", command):
        return "pip"
    return command


def allowed(original: list[Word], text: str) -> bool:
    parsed = words(text) if safe(text) else []
    if not parsed or any(word.quote for word in parsed) or parsed[0].value in BLOCKED - {"sudo"}:
        return False
    old, new = [word.value for word in original], [word.value for word in parsed]
    if new[0] == "sudo" and (not old or old[0] != "sudo" or len(new) < 3 or
                             new[1] not in {"apt", "apt-get"} or
                             new[2] not in {"download", "list", "policy", "search", "show", "update"}):
        return False
    if (not old or new[0] in KEYWORDS or any(word in DANGEROUS for word in new[1:]) or
            re.fullmatch(r"(?:ba|da|z|fi|k|c|tc)?sh|(?:python|pypy)[\d.]*|ruby|perl|node|php|awk", new[0])
            and any(word in {"-c", "-e", "--eval", "-E", "-r"} for word in new[1:])):
        return False
    if (new[:3] == ["docker", "compose", "down"] or new[:2] in
            (["docker-compose", "down"], ["kubectl", "apply"], ["systemctl", "stop"], ["git", "credential"])):
        return False
    return not any(word.startswith(("--force=", "--password=", "--token=")) for word in new[1:])


def render_path(value: str, raw: str) -> str:
    # Use the user's opening quote when it remains open. Otherwise escape literal spaces and quotes.
    if raw.startswith("'") and "'" not in value and not value.startswith("~"):
        return "'" + value + "'"
    if raw.startswith('"') and not value.startswith("~"):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return "".join("\\" + char if char in " '\"\\" else char for char in value)


class Engine:
    """A small per-pane index. Only the worker thread reads local directories."""

    def __init__(self):
        self.lock = Lock()
        self.path_key = None
        self.executables = frozenset()
        self.path_complete = False
        self.mounts = ()
        self.directory_key = None
        self.directory = ()
        self.expires = self.dir_expires = 0.0

    def local(self, path: str) -> bool:
        return not any(path == mount or path.startswith(mount.rstrip("/") + "/") for mount in self.mounts)

    def refresh_mounts(self):
        # The work stays inside local filesystems, including when PATH contains an automount.
        offline_filesystems = {"ext2", "ext3", "ext4", "btrfs", "xfs", "zfs", "tmpfs", "ramfs", "overlay",
                               "squashfs", "erofs", "rootfs", "f2fs", "vfat", "exfat", "ntfs3", "ubifs"}
        mounts = []
        try:
            with open("/proc/self/mountinfo", encoding="utf-8", errors="surrogateescape") as handle:
                for line in handle:
                    entry, _, filesystem = line.partition(" - ")
                    fields = entry.split()
                    if len(fields) >= 5 and filesystem.split()[:1] and filesystem.split()[0] not in offline_filesystems:
                        mounts.append(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4]))
        except OSError:
            mounts = ["/"]
        self.mounts = tuple(mounts)

    def list_files(self, path, *, commands=False):
        result = []
        if not self.local(path) or SENSITIVE.search(path):
            return (), False
        try:
            # Resolve each existing prefix before touching the next component of a symlink target.
            path = self.resolve(path)
            if not path:
                return (), False
            with os.scandir(path) as entries:
                for index, entry in enumerate(entries):
                    if index >= 4096:
                        return tuple(sorted(result)), False
                    if commands:
                        if not safe_name(entry.name):
                            continue
                        target = self.resolve(entry.path) if entry.is_symlink() else entry.path
                        if target and self.local(target):
                            try:
                                if stat.S_ISREG(os.stat(target).st_mode) and os.access(target, os.X_OK):
                                    result.append((entry.name, False))
                            except (FileNotFoundError, NotADirectoryError):
                                continue
                    elif safe(entry.name) and self.local(entry.path):
                        target = self.resolve(entry.path) if entry.is_symlink() else None
                        result.append((entry.name, (bool(target) and os.path.isdir(target)) or
                                       entry.is_dir(follow_symlinks=False)))
        except (FileNotFoundError, NotADirectoryError):
            return tuple(sorted(result)), True
        except (OSError, ValueError):
            return tuple(sorted(result)), False
        return tuple(sorted(result)), True

    def resolve(self, path):
        pending = path.split("/")[1:]
        parts = []
        links = 0
        while pending:
            part = pending.pop(0)
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            candidate = "/" + "/".join([*parts, part])
            if not self.local(candidate):
                return None
            try:
                target = os.readlink(candidate)
            except OSError:
                parts.append(part)
                continue
            links += 1
            if links > 24:
                return None
            if target.startswith("/"):
                parts = []
            pending = target.split("/") + pending
        return "/" + "/".join(parts)

    def commands(self, context):
        directories = tuple(dict.fromkeys(os.path.join(context.cwd, item)
                                         for item in context.path.split(":")[:32]))
        key = (context.path, directories)
        if self.path_key != key or monotonic() >= self.expires:
            self.refresh_mounts()
            names = set()
            complete = context.path_known and len(context.path.split(":")) <= 32
            for folder in directories if context.path_known else ():
                entries, scanned = self.list_files(folder, commands=True)
                names.update(name for name, _ in entries)
                complete &= scanned
                if len(names) >= 8192:
                    complete = False
                    break
            self.path_key = key
            self.executables = frozenset(names)
            self.path_complete = complete
            self.expires = monotonic() + 15
        return self.executables | context.names | KEYWORDS

    def missing_command(self, name, context):
        if self.path_complete:
            return True
        if not context.path_known or len(context.path.split(":")) > 32:
            return False
        for folder in dict.fromkeys(context.path.split(":")):
            path = os.path.join(context.cwd, folder, name)
            target = self.resolve(path)
            if target is None:
                return False
            try:
                if stat.S_ISREG(os.stat(target).st_mode) and os.access(target, os.X_OK):
                    return False
            except (FileNotFoundError, NotADirectoryError):
                continue
            except OSError:
                return False
        return True

    def paths(self, value, word, context, directories=False):
        prefix, slash, leaf = value.rpartition("/")
        folder = prefix + slash
        if value.startswith("~") and not value.startswith("~/"):
            return (), leaf, folder
        if value.startswith("~/"):
            if not context.home.startswith("/") or word.start == word.end:
                return (), leaf, folder
            directory = os.path.join(context.home, folder[2:])
        else:
            directory = os.path.join(context.cwd, folder)
        if self.directory_key != directory or monotonic() >= self.dir_expires:
            entries, _ = self.list_files(directory)
            self.directory_key, self.directory = directory, entries
            self.dir_expires = monotonic() + 1
        return tuple(name for name, is_dir in self.directory
                     if (not directories or is_dir) and (leaf.startswith(".") or not name.startswith("."))
                     and (folder or not name.startswith("-"))), leaf, folder

    def command_paths(self, line, word, context, options, status):
        if status is not None or not options["inline"] or word.value.startswith("~") and not line.startswith("~"):
            return (), ()
        self.commands(context)
        names, leaf, folder = self.paths(word.value, word, context)
        if leaf in names:
            return (), ()
        matches = []
        for name in names:
            if not name.startswith(leaf) or name in BLOCKED:
                continue
            path = folder + name
            target = self.resolve(os.path.join(context.home, path[2:]) if path.startswith("~/")
                                  else os.path.join(context.cwd, path))
            if not target or not os.access(target, os.X_OK):
                continue
            text = line[:word.start] + render_path(path, line[word.start:word.end])
            if text.startswith(line) and allowed([word], text):
                matches.append(Candidate(text, "Path"))
        matches.sort(key=lambda candidate: (len(candidate.text), candidate.text))
        return tuple(matches[:options["candidates"] if options["multiple"] else 1]), ()

    def suggest(self, line, context, options, *, status=None, known_command=False):
        with self.lock:
            return self.rank(line, context, options, status, known_command)

    def rank(self, line, context, options, status, known_command):
        if not line or status == 126 or status is not None and status >= 128 or not safe(line) or not context.cwd.startswith("/"):
            return (), ()
        tokens = words(line)
        if not tokens:
            return (), ()
        if not NAME.fullmatch(tokens[0].value):
            if len(tokens) == 1 and tokens[0].value.startswith(("/", "./", "../", "~/")) and options["paths"]:
                return self.command_paths(line, tokens[0], context, options, status)
            return (), ()
        valid = self.commands(context)
        head = tokens[0].value
        offset = 1 if head == "sudo" else 0
        if head in BLOCKED and (not offset or len(tokens) < 2):
            return (), ()
        command = tokens[offset].value
        if offset and command not in {"apt", "apt-get"}:
            return (), ()
        if command in KEYWORDS:
            return (), ()
        canonical = available_context(command)
        typed = tuple(word.value for word in tokens[offset + 1:])
        history = context.history[:128] if options["history"] else ()
        count = Counter(entry for entry in history if entry in HISTORY and entry.split()[0] in valid)
        recent = {entry: -index for index, entry in reversed(tuple(enumerate(history))) if entry in count}
        prefix, fixes = {}, []
        limit = 2 if options["confidence"] < 75 else 1

        def offer(text, kind, priority):
            if text != line and text.startswith(line) and allowed(tokens, text):
                rank = (-count[text], text != context.recent_here, -recent.get(text, -128), priority, len(text), text)
                item = (rank, Candidate(text, kind))
                if text not in prefix or rank < prefix[text][0]:
                    prefix[text] = item

        def edit(word, replacement, kind, delta):
            text = line[:word.start] + replacement + line[word.end:]
            if text != line and allowed(tokens, text):
                fixes.append(((delta, -count[text], -recent.get(text, -128), len(text), text), Candidate(text, kind)))

        def correct(word, choices, kind, build=lambda item: item):
            if len(word.value) < (3 if kind == "Command" else 2) or len(word.value) > 80 or word.quote:
                return
            if word.value in choices:
                return
            for choice in choices:
                delta = distance(word.value, choice, limit if len(word.value) >= 6 else 1)
                if delta <= (limit if len(word.value) >= 6 else 1):
                    edit(word, build(choice), kind, delta)

        fix = options["failed"] if status is not None else options["typos"]
        if status is None and options["inline"] and options["history"]:
            for entry in count:
                offer(entry, "History", 1)
        if not offset and len(tokens) == 1 and head not in valid and not known_command and status is None:
            for name in valid - KEYWORDS:
                if name.startswith(line):
                    offer(name, "Command", 2)
        if command not in valid:
            if (fix and not offset and not known_command and (status == 127 or self.missing_command(command, context))
                    and (not prefix or status is not None)):
                choices = valid - KEYWORDS - BLOCKED
                if status == 127:
                    for name in choices:
                        if name.startswith(head):
                            edit(tokens[0], name, "Command", 0)
                if not fixes:
                    correct(tokens[0], choices, "Command")
        elif status != 127 and typed:
            for index, word in enumerate(tokens[offset + 1:]):
                last = index == len(typed) - 1
                if not last and not fix:
                    continue
                parent = (canonical, *typed[:index])
                contextual = set(CONTEXT.get(parent, "").split()) if options["context"] else set()
                flags = set(FLAGS.get(parent, FLAGS.get((canonical,), "")).split()) if options["context"] else set()
                if options["context"] and canonical in {p[0] for p in CONTEXT | FLAGS} - NO_HELP:
                    flags.add("--help")
                if word.value.startswith("-"):
                    choices = flags
                    kind = "Option"
                else:
                    choices = contextual
                    kind = "Subcommand"
                    if canonical == "git" and index == 0:
                        choices.update(name[4:] for name in valid if name.startswith("git-"))
                if last and status is None and word.value not in choices and (word.value or contextual):
                    for item in choices:
                        if item.startswith(word.value):
                            end = PREFERRED.get((*parent, item), "") if word.value else ""
                            offer(line[:word.start] + item + (" " + end if end else ""), kind, 0)
                if fix and choices:
                    # Git extensions and user flags can be valid. Restrict guesses to nearby known forms.
                    matching = [item for item in choices if item.startswith(word.value)]
                    if matching and status is not None and word.value and word.value not in choices:
                        for item in matching:
                            edit(word, item, kind, 0)
                    elif not matching:
                        correct(word, choices, kind)
                    if fixes:
                        break
                if (options["paths"] and last and word.value and not word.value.startswith("-")
                        and (canonical in PATH_COMMANDS | DIRECTORIES or word.value.startswith(("/", "./", "../", "~/")))):
                    if word.value.startswith("~") and line[word.start:word.start + 1] != "~":
                        continue
                    names, leaf, folder = self.paths(word.value, word, context, canonical in DIRECTORIES)
                    build = lambda item: render_path(folder + item, line[word.start:word.end])
                    if leaf not in names:
                        for name in names:
                            if name.startswith(leaf):
                                if status is None:
                                    offer(line[:word.start] + build(name), "Path", 0)
                                elif fix and leaf:
                                    edit(word, build(name), "Path", 0)
                    if fix and not prefix and leaf and not any(name.startswith(leaf) for name in names):
                        correct(Word(leaf, word.start, word.end, word.quote), names, "Path", build)
        matches = tuple(item for _, item in sorted(prefix.values(), key=lambda pair: pair[0])) if options["inline"] else ()
        unique = {item.text: (rank, item) for rank, item in reversed(sorted(fixes, key=lambda pair: pair[0]))}
        corrections = tuple(item for _, item in sorted(unique.values(), key=lambda pair: pair[0]))
        max_results = options["candidates"] if options["multiple"] else 1
        return matches[:max_results], () if matches else corrections[:max_results]
