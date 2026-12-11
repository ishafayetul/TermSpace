from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from termspace import model, notebook


class NotebookTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name) / "notebooks"
        self.store = notebook.NotebookStore(self.root)
        self.scope = "a" * 32

    def add_note(self, scope=notebook.GLOBAL):
        return next(iter(self.store.create(scope, [("Setup", "# Build\nRun the tests.", {})]).items()))

    def test_reopen_scopes_revision_and_search(self):
        ident, note = self.add_note()
        other_id, _ = self.add_note(self.scope)
        reopened = notebook.NotebookStore(self.root)
        self.assertEqual(reopened.load(notebook.GLOBAL), {ident: note})
        self.assertEqual(list(reopened.load(self.scope)), [other_id])
        latest = reopened.save(notebook.GLOBAL, ident, note["revision"],
                               {"title": "Docker Build", "tags": ["Local"], "pinned": True})
        self.assertEqual(notebook.matching_notes(reopened.load(notebook.GLOBAL), "docker local"),
                         [(ident, latest)])
        with self.assertRaises(model.Invalid):
            self.store.save(notebook.GLOBAL, ident, note["revision"], {"body": "Stale edit."})
        with self.assertRaises(model.Invalid):
            self.store.delete(notebook.GLOBAL, ident, note["revision"])
        self.store.delete(notebook.GLOBAL, ident, latest["revision"])
        self.assertEqual(reopened.load(notebook.GLOBAL), {})

    def test_atomic_backup_failure_and_private_paths(self):
        ident, note = self.add_note()
        before = (self.root / "global.json").read_bytes()
        with patch("termspace.store.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.store.save(notebook.GLOBAL, ident, note["revision"], {"body": "Save"})
        self.assertEqual((self.root / "global.json").read_bytes(), before)
        self.store.save(notebook.GLOBAL, ident, note["revision"], {"body": "Save"})
        self.assertEqual((self.root / "global.json.previous").read_bytes(), before)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        for file in self.root.iterdir():
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
            self.assertFalse(file.name.startswith(".tmp-"))
        with self.assertRaises(model.Invalid):
            self.store.load("../external")
        (self.root / (self.scope + ".json")).symlink_to(self.root / "global.json")
        with self.assertRaises(OSError):
            self.store.load(self.scope)

    def test_preview_and_export_are_text(self):
        literal = '<script>alert(1)</script> ![remote](https://example.invalid/p.png)'
        note = {"title": "Notes", "body": f"## Setup\n{literal}\n[bad](javascript:alert(1))\n- [x] Done"}
        lines = list(notebook.preview_lines(note["body"]))
        self.assertIn((literal, ""), lines)
        self.assertIn(("[bad](javascript:alert(1))", ""), lines)
        self.assertIn(("☑ Done", ""), lines)
        path = self.root.parent / "note.md"
        notebook.export_text(path, notebook.markdown(note))
        self.assertIn(literal, path.read_text())
        with self.assertRaises(FileExistsError):
            notebook.export_text(path, "Other")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_secret_detection_reports_category_and_redacts_only_on_request(self):
        text = 'PORT=8443\npassword = "synthetic-fixture"\nAuthorization: Bearer synthetic-fixture'
        self.assertCountEqual(notebook.sensitive(text), ["credential assignment", "authorization header"])
        self.assertIn("PORT=8443", notebook.redact(text))
        self.assertNotIn("synthetic-fixture", notebook.redact(text))

    def test_builtin_templates_presets_and_empty_sections(self):
        from termspace import note_templates as templates

        self.assertEqual(len(templates.BUILTINS), 10)
        self.assertEqual(len(templates.PRESETS), 7)
        task = templates.body(templates.BUILTINS["Task Tracker"])
        self.assertIn("## Status\n\nPending", task)
        self.assertIn("- [ ]", task)
        exported = notebook.markdown({"title": "Task", "body": task})
        self.assertIn("Pending", exported)
        self.assertNotIn("## Task checklist", exported)
        fenced = "```sh\n## Literal\n```\n## Empty\n\n## Filled\n\nEvidence"
        exported = notebook.markdown({"title": "Example", "body": fenced})
        self.assertIn("## Literal", exported)
        self.assertNotIn("## Empty", exported)
        self.assertIn("## Filled", exported)
        self.store.create(self.scope, [("Tasks", "My own tasks", {})])
        added = self.store.create(self.scope, [("Tasks", task, {}), ("Setup", "New", {})],
                                  skip_existing_titles=True)
        self.assertEqual(len(added), 1)
        self.assertEqual({note["body"] for note in self.store.load(self.scope).values()},
                         {"My own tasks", "New"})

    def test_capture_removes_terminal_controls_and_classifies_locally(self):
        raw = ("\x1b[31mhello\x1b[0m\r\n\x1b]52;c;clipboard\x07"
               "\x1bPignored\x1b\\line\x9b0m\u202enext\x1b]unfinished")
        self.assertEqual(notebook.capture_text(raw), "hello\nlinenext")
        for line, kind in [('{"ok":true}', "JSON"), ("Error: unavailable", "Troubleshooting"),
                           ("$ git status", "Command"), ("./config.yaml", "File reference"),
                           ("- [ ] Run tests", "Checklist")]:
            self.assertEqual(notebook.suggest(line), kind)
        block = notebook.format_capture("$ git status", "Command")
        self.assertEqual(notebook.command_at(block, 10), "git status")
        self.assertEqual(notebook.command_at("```text\ngit status\n```", 10), "")
        self.assertIn("````text\n", notebook.fenced("Nested ``` code", "text"))

    def test_custom_template_validation_and_scope_independence(self):
        from termspace import note_templates as templates

        store = notebook.TemplateStore(self.root)
        source = templates.document("Local Template", [("Configure", "checklist"), ("Verify", "command")])
        store.save(source)
        ident = next(iter(store.load()))
        _, fields = templates.validate_template(source)
        note_id, note = next(iter(self.store.create(
            self.scope, [("From template", templates.body(fields), {})]).items()))
        updated = templates.document("Local Template", [("Change", "text")])
        store.save(updated, ident=ident, expected=source)
        self.assertIn("## Verify", self.store.load(self.scope)[note_id]["body"])
        with self.assertRaises(model.Invalid):
            store.save(None, ident=ident, expected=source)
        for raw in (source | {"execute": "echo fixture"},
                    source | {"fields": [{"name": "Test", "type": "exec"}]},
                    source | {"schema_version": 2},
                    source | {"fields": [{"name": "PASSWORD=synthetic-fixture", "type": "text"}]}):
            with self.assertRaises(model.Invalid):
                store.save(raw)
        self.assertEqual(self.store.load(self.scope)[note_id], note)

    def test_resume_overview_uses_recorded_status_and_modification_dates(self):
        notes = {
            "task": {"title": "Configure", "pinned": True, "modified": 100,
                     "body": "## Status\n\nCompleted\n\n## Next action\n\nRun a check."},
            "next": {"title": "Next", "pinned": False, "modified": 200, "body": "## Status\n\nBlocked"},
            "error": {"title": "Failure", "pinned": False, "modified": 300,
                      "body": "## Status\n\nInvestigating"},
        }
        summary = notebook.resume_summary(notes)
        self.assertEqual(summary["modified"], 300)
        self.assertEqual(summary["recent"], ["Failure", "Next", "Configure"])
        self.assertEqual((summary["complete"], summary["tasks"]), (1, 2))
        self.assertEqual(summary["blocked"], ["Next"])
        self.assertEqual(summary["issues"], ["Failure"])
        self.assertEqual(summary["next_actions"], ["Run a check."])
