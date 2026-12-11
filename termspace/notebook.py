"""Validated local Markdown notebooks and optimistic per-note revisions."""

import json
import re
from time import time
from uuid import uuid4

from . import model
from . import note_templates as templates
from .store import Store, local_parent, write_export

NOTE_BYTES = 128 * 1024
SCOPE_BYTES = 2 * 1024 * 1024
SCOPE_NOTES = 256
TEMPLATE_BYTES = 64 * 1024
GLOBAL = "global"
SORTS = ("Name", "Recently created", "Recently modified")
SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----"
                              r"[\s\S]*?(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----|\Z)"),
    "authorization header": re.compile(r"(?im)\bauthorization[\s\"']{0,3}:[ \t]*(?:bearer|basic)[ \t]+[^\s\"']+"),
    "credential assignment": re.compile(
        r"""(?ix)\b[\w.-]{0,60}(?:password|passwd|token|secret|apikey|api_key|access_key)"""
        r"""[\w.-]{0,30}["']?[ \t]{0,12}[:=][ \t]{0,12}(?:"[^"\n]+"|'[^'\n]+'|[^\s,;"']+)"""),
    "connection string": re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,24}://[^\s/@:]{1,128}:[^\s/@]+@"),
    "access token": re.compile(r"\b(?:(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_[A-Za-z0-9]{20,}|"
                               r"github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{12,})\b"),
}
TERMINAL_SEQUENCE = re.compile(
    r"(?:\x1b\]|\x9d)[\s\S]*?(?:\x07|\x1b\\|\x9c|\Z)"
    r"|(?:\x1b[P_X^]|[\x90\x98\x9e\x9f])[\s\S]*?(?:\x1b\\|\x9c|\Z)"
    r"|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?"
    r"|\x1b[ -/]*[0-~]?")


def valid_text(text, limit=NOTE_BYTES, *, terminal=False):
    model.require(type(text) is str and len(text) <= limit and "\0" not in text,
                  "Notebook text exceeds its size limit or contains invalid characters.")
    if not terminal:
        model.require(not re.search(r"[\x01-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", text),
                      "Notebook text contains control characters.")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeError as exc:
        raise model.Invalid("Notebook text contains invalid Unicode.") from exc
    model.require(size <= limit, "Notebook text exceeds its size limit.")
    return text


def sensitive(text):
    return [name for name, pattern in SECRET_PATTERNS.items() if pattern.search(text)]


def redact(text):
    for pattern in SECRET_PATTERNS.values():
        text = pattern.sub("[REDACTED]", text)
    return text


def capture_text(text):
    valid_text(text, terminal=True)
    text = TERMINAL_SEQUENCE.sub("", text).replace("\r\n", "\n")
    return "".join(char for char in text if char in "\n\t" or not model.invisible(char))


def fenced(text, language):
    width = max((len(match[0]) for match in re.finditer(r"`{3,}", text)), default=2) + 1
    marker = "`" * width
    separator = "" if text.endswith("\n") else "\n"
    return f"{marker}{language}\n{text}{separator}{marker}\n"


def suggest(text):
    stripped = text.strip()
    if stripped.startswith(("{", "[")):
        try:
            if isinstance(json.loads(stripped), (dict, list)):
                return "JSON"
        except (ValueError, RecursionError):
            pass
    if re.search(r"(?im)^\s*(?:error:|fatal:|traceback \(|\w*Error:)", stripped):
        return "Troubleshooting"
    if re.match(r"^(?:[-+*] \[[ xX]\] )", stripped):
        return "Checklist"
    if re.fullmatch(r"(?:/|\./|~/)[^\s`]+", stripped):
        return "File reference"
    if "\n" not in stripped and re.match(r"^(?:\$ |(?:git|docker|ros2|colcon|sudo|python3?|kubectl|"
                                         r"cd|ls|make|systemctl)\s)", stripped):
        return "Command"
    if re.search(r"(?m)^\s*(?:def |class |function |#include |import |const )", stripped):
        return "Code"
    return "Terminal output" if "\n" in stripped else "Plain text"


def format_capture(text, kind):
    language = {"Command": "sh", "Terminal output": "text", "JSON": "json", "Code": ""}.get(kind)
    if language is not None:
        if kind == "Command" and text.startswith("$ "):
            text = text[2:]
        return fenced(text, language)
    if kind == "File reference" and "`" not in text and "\n" not in text:
        return "`" + text + "`"
    return text


def command_at(text, offset):
    fence = ""
    start = 0
    position = 0
    for line in text.splitlines(keepends=True):
        if marker := re.match(r"^[ \t]{0,3}(`{3,}|~{3,})([^\n]*)", line):
            if not fence:
                fence, kind = marker[1], marker[2].strip()
                start = position + len(line)
                opening = position
            elif (marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                  and not marker[2].strip()):
                if kind in {"sh", "bash", "shell"} and opening <= offset <= position:
                    return text[start:position].rstrip("\n")
                fence = ""
        position += len(line)
    return ""


def notes_document(raw):
    model.mapping(raw, {"schema_version", "notes"})
    model.require(type(raw.get("schema_version")) is int and raw["schema_version"] == 1,
                  "Unsupported Notebook schema.")
    notes = raw.get("notes", {})
    model.require(type(notes) is dict and len(notes) <= SCOPE_NOTES, "Too many Notebook notes.")
    for ident, note in notes.items():
        model.identifier(ident)
        model.mapping(note, {"title", "body", "tags", "pinned", "created", "modified", "revision"})
        model.label(note.get("title"))
        valid_text(note.get("body"))
        tags = note.get("tags")
        model.require(type(tags) is list and len(tags) <= 20, "A note can have up to 20 tags.")
        for tag in tags:
            model.label(tag)
        model.require(type(note.get("pinned")) is bool, "Invalid note pin.")
        for key in ("created", "modified"):
            model.integer(note.get(key), 0, 253402300799999)
        model.identifier(note.get("revision"))
    return notes


def matching_notes(notes, query="", order="Recently modified"):
    words = query.casefold().split()
    items = []
    for ident, note in notes.items():
        if words:
            text = " ".join([note["title"], *note["tags"], note["body"]]).casefold()
            if not all(word in text for word in words):
                continue
        items.append((ident, note))
    date = {"Recently created": "created", "Recently modified": "modified"}.get(order)
    return sorted(items, key=lambda item: (not item[1]["pinned"], -item[1][date] if date else 0,
                                           item[1]["title"].casefold(), item[0]))


class NotebookStore:
    def __init__(self, root):
        self.root = root

    def scope(self, scope):
        name = GLOBAL if scope == GLOBAL else model.identifier(scope)
        return Store(self.root, name + ".json", size=SCOPE_BYTES, backup=True)

    def load(self, scope):
        return notes_document(self.scope(scope).load())

    def create(self, scope, entries, *, skip_existing_titles=False):
        now = int(time() * 1000)
        created = {}
        for title, body, fields in entries:
            model.mapping(fields, {"tags", "pinned"})
            created[uuid4().hex] = {"title": title, "body": body, "tags": [], "pinned": False,
                                   "created": now, "modified": now, "revision": uuid4().hex} | fields

        def change(raw):
            notes = notes_document(raw)
            if skip_existing_titles:
                existing = {note["title"].casefold() for note in notes.values()}
                for ident, note in list(created.items()):
                    if note["title"].casefold() in existing:
                        del created[ident]
            data = {"schema_version": 1, "notes": notes | created}
            notes_document(data)
            return data
        self.scope(scope).update(change)
        return created

    def save(self, scope, ident, revision, fields):
        model.mapping(fields, {"title", "body", "pinned", "tags"})
        model.identifier(ident)

        def change(raw):
            notes = notes_document(raw)
            prior = notes.get(ident)
            model.require(prior and prior["revision"] == revision,
                          "This note changed in another window. Your edits are still here.")
            notes[ident] = prior | fields | {"modified": int(time() * 1000), "revision": uuid4().hex}
            data = {"schema_version": 1, "notes": notes}
            notes_document(data)
            return data
        return self.scope(scope).update(change)["notes"][ident]

    def delete(self, scope, ident, revision):
        def change(raw):
            notes = notes_document(raw)
            model.require(ident in notes and notes[ident]["revision"] == revision,
                          "This note changed in another window. Reopen it before deleting.")
            del notes[ident]
            return {"schema_version": 1, "notes": notes}
        self.scope(scope).update(change)

    def delete_scope(self, scope, expected):
        model.require(scope != GLOBAL, "Only a Workspace Notebook can be removed here.")

        def change(raw):
            model.require(notes_document(raw) == expected, "Notebook changed before deletion.")
            return {"schema_version": 1, "notes": {}}
        self.scope(scope).update(change, discard_backup=True)


def export_text(path, text, *, limit=NOTE_BYTES + 2048):
    content = valid_text(text, limit).encode("utf-8")
    with local_parent(path) as folder:
        write_export(folder, path.name, content)


def markdown(note):
    safe_title = re.sub(r"([\\`*_{}\[\]()#+.!<>|~])", r"\\\1", note["title"])
    return f"# {safe_title}\n\n{templates.without_empty_sections(note['body']).rstrip()}\n"


def preview_lines(body):
    """Render a small Markdown subset as GTK text and tags; URLs remain inert."""
    fence = ""
    for line in body.split("\n"):
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not line[marker.end():].strip():
                fence = ""
            else:
                yield line, "code"
        elif marker:
            fence = marker[1]
        elif heading := re.match(r"^\s{0,3}#{1,6}[ \t]+(.+)$", line):
            yield heading[1], "heading"
        elif check := re.match(r"^([ \t]*)[-+*] \[([ xX])\] (.*)", line):
            yield check[1] + ("☐ " if check[2] == " " else "☑ ") + check[3], ""
        elif re.match(r"^[ \t]*[-+*] ", line):
            yield re.sub(r"^([ \t]*)[-+*] ", r"\1• ", line, count=1), ""
        elif line.startswith("> "):
            yield line[2:], "quote"
        elif line.strip() in ("---", "***", "___"):
            yield "────────────────", "quote"
        else:
            yield line, ""


def plain_text(note):
    body = templates.without_empty_sections(note["body"]).rstrip()
    return note["title"] + "\n\n" + "\n".join(text for text, _ in preview_lines(body)) + "\n"


class TemplateStore:
    def __init__(self, root):
        self.store = Store(root, "templates.json", size=TEMPLATE_BYTES, backup=True)

    @staticmethod
    def validate(raw):
        model.mapping(raw, {"schema_version", "templates"})
        model.require(type(raw.get("schema_version")) is int and raw["schema_version"] == 1,
                      "Unsupported template catalog schema.")
        items = raw.get("templates", {})
        model.require(type(items) is dict and len(items) <= 100, "Too many custom templates.")
        names = {name.casefold() for name in templates.BUILTINS}
        for ident, document in items.items():
            model.identifier(ident)
            name, _ = templates.validate_template(document)
            model.require(not sensitive("\n".join([name, *(field["name"] for field in document["fields"])])),
                          "Possible credentials in template headings. Use credential references.")
            model.require(name.casefold() not in names, "A template with this name already exists.")
            names.add(name.casefold())
        return items

    def load(self):
        return self.validate(self.store.load())

    def save(self, document, *, ident="", expected=None):
        def change(raw):
            items = self.validate(raw)
            if ident:
                model.identifier(ident)
                model.require(ident in items and items[ident] == expected,
                              "This template changed in another window.")
            if document is None:
                del items[ident]
            else:
                items[ident or uuid4().hex] = document
            result = {"schema_version": 1, "templates": items}
            self.validate(result)
            return result
        self.store.update(change)


def resume_summary(notes):
    recent, pinned, blocked, issues, progress, next_actions = [], [], [], [], [], []
    complete = tasks = 0
    last_modified = 0
    for note in sorted(notes.values(), key=lambda item: -item["modified"]):
        name = note["title"]
        last_modified = max(last_modified, note["modified"])
        if len(recent) < 5:
            recent.append(name)
        if note["pinned"] and len(pinned) < 8:
            pinned.append(name)
        _, parts = templates.sections(note["body"])
        fields = {heading[2:].strip().casefold(): content.strip() for heading, content in parts}
        status = fields.get("status")
        if status in templates.TASK_STATUSES:
            tasks += 1
            complete += status == "Completed"
            if status == "Blocked" and len(blocked) < 5:
                blocked.append(name)
        if status in templates.ISSUE_STATUSES[:2] and len(issues) < 5:
            issues.append(name)
        if entry := fields.get("work completed") or fields.get("current progress"):
            if not progress:
                progress.append(entry[:300])
        if entry := fields.get("next action") or fields.get("next actions"):
            if len(next_actions) < 5:
                next_actions.append(entry[:160])
    return {"modified": last_modified, "recent": recent, "pinned": pinned, "blocked": blocked,
            "issues": issues, "progress": progress, "next_actions": next_actions,
            "tasks": tasks, "complete": complete}
