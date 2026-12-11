"""Offline providers and the Bash adapter, exercised without a user's shell files."""

import os
import pty
import select
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from termspace.assistance import Context, Engine, distance, safe
from termspace.model import ASSISTANCE, Invalid, assistance

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = "git docker ros2 colcon sudo apt ls python3 mkdir cat bash command rm kubectl systemctl".split()


class EngineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.cwd = self.root / "work"
        self.cwd.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in COMMANDS:
            self.make_executable(name)
        self.engine = Engine()
        self.context = Context(str(self.cwd), str(self.root), str(self.bin), frozenset({"cd", "my-alias", "my_func"}))

    def make_executable(self, name):
        item = self.bin / name
        item.write_text("#!/bin/sh\nexit 0\n")
        item.chmod(0o700)

    def query(self, line, *, shell=None, status=None, **options):
        suggestions, fixes = self.engine.suggest(line, shell or self.context, ASSISTANCE | options, status=status)
        return [x.text for x in suggestions], [x.text for x in fixes]

    def test_discovery_context_and_fixes(self):
        for typed, expected in {
            "doc": "docker", "my-al": "my-alias", "my_fu": "my_func", "git sta": "git status",
            "docker com": "docker compose up", "ros2 top": "ros2 topic list", "colcon bu": "colcon build",
            "sudo apt up": "sudo apt update", "ls --he": "ls --help",
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(self.query(typed)[0][0], expected)
        for typed, expected in {
            "gti status": "git status", "dokcer ps -a": "docker ps -a", "pyhton3 main.py": "python3 main.py",
            "git statsu": "git status", "ros2 topci list": "ros2 topic list", "colcon biuld": "colcon build",
            "docker comptose up": "docker compose up", "sudo apt udpate": "sudo apt update",
            "ls --hlep": "ls --help", "mkidr test": "mkdir test",
        }.items():
            with self.subTest(typed=typed):
                self.assertEqual(self.query(typed), ([], [expected]))
        self.assertEqual(self.query("git status"), ([], []))
        self.assertEqual(self.query("gti status", status=127), ([], ["git status"]))
        self.assertEqual(self.query("git statsu", status=1), ([], ["git status"]))
        self.assertEqual(self.query("git sta --short", status=1), ([], ["git status --short"]))
        self.assertEqual(self.query("doc ps", status=127), ([], ["docker ps"]))
        self.assertEqual(self.query("ls --hlep", status=2), ([], ["ls --help"]))
        self.assertEqual(self.query("gti status", status=126), ([], []))
        self.assertEqual(self.query("gti status", status=130), ([], []))
        self.make_executable("gti")
        self.engine.expires = 0
        self.assertEqual(self.query("gti status"), ([], []))

    def test_path_quoting_unicode_and_working_directory(self):
        for name in ("My notes.txt", "日本語.txt", "বাংলা.txt", "config.yaml", ".local-test"):
            (self.cwd / name).touch()
        (self.root / "Documents").mkdir()
        (self.cwd / "Documents").mkdir()
        (self.root / "config.yml").touch()
        cases = {
            "cat My": "cat My\\ notes.txt", "cat 'My": "cat 'My notes.txt'", 'cat "My': 'cat "My notes.txt"',
            "cat 日": "cat 日本語.txt", "cat বা": "cat বাংলা.txt", "cat config.ya": "cat config.yaml",
            "cat .local": "cat .local-test", "cd ~/Doc": "cd ~/Documents", "cd Doc": "cd Documents",
            f"cd {self.root}/Doc": f"cd {self.root}/Documents",
        }
        for typed, expected in cases.items():
            with self.subTest(typed=typed):
                self.assertEqual(self.query(typed), ([expected], []))
        self.assertEqual(self.query("cd Documnts"), ([], ["cd Documents"]))
        self.assertEqual(self.query("cd Doc", status=1), ([], ["cd Documents"]))
        self.assertEqual(self.query("cat config.zaml", status=1), ([], ["cat config.yaml"]))
        self.assertEqual(self.query("cat Config.ya", typos=False), ([], []))
        self.assertEqual(self.query("cat config.y", shell=Context(str(self.root), str(self.root), str(self.bin),
                                                                   self.context.names)), (["cat config.yml"], []))

    def test_history_settings_and_deterministic_ranking(self):
        ctx = Context(self.context.cwd, self.context.home, self.context.path, self.context.names,
                      ("docker ps -a", "docker ps", "docker ps", "docker ps --token credential", "docker ps | unknown"))
        self.assertEqual(self.query("docker p", shell=ctx)[0][0], "docker ps")
        self.assertEqual(self.query("docker ps", shell=ctx)[0], ["docker ps -a"])
        self.assertEqual(self.query("docker ps", shell=ctx, history=False), ([], []))
        self.assertEqual(self.query("git sta", inline=False), ([], []))
        self.assertEqual(self.query("git sta", context=False), ([], []))
        self.assertEqual(self.query("gti status", typos=False), ([], []))
        self.assertEqual(self.query("gti status", failed=False, status=127), ([], []))

    def test_privacy_unsafe_tokens_and_completion_providers(self):
        for name in ("unsafe;other", "unsafe\nother", "unsafe\x1b[31m", "unsafe\u202eother", "unsafe-password.txt",
                     "unsafe`other`", "unsafe$other", "unsafe|other"):
            (self.cwd / name).touch()
        for line in ("cat unsafe", "gti status; echo hello", "dokcer $(whoami)", "dokcer ps --token dummy",
                     "git --password dummy", "ls \x1b]52;c;AAAA\x07", "dokcer compose prune", "rmm -rf /",
                     "sud apt update", "git reest --hard", "bsh -c 'rm -rf /'", "xmkyfs test", "docker compose do"):
            with self.subTest(line=line):
                self.assertEqual(self.query(line), ([], []))
        self.assertFalse(safe("cat .ssh/id_ed25519"))
        self.assertFalse(safe("gti https://demo.invalid"))
        marker = self.cwd / "executed"
        script = self.bin / "docker"
        script.write_text(f"#!/bin/sh\nprintf x > '{marker}'\n")
        self.assertEqual(self.query("docker com")[0], ["docker compose up"])
        self.assertFalse(marker.exists())

    def test_fuzzy_operations_and_settings_validation(self):
        for typo in ("gti", "gi", "giit", "got"):
            self.assertEqual(distance(typo, "git", 1), 1)
        self.assertEqual(distance("zzz", "git", 1), 2)
        self.assertFalse(assistance({})["enabled"])
        for invalid in ({"color": "red"}, {"opacity": float("nan")}, {"debounce": -1}, {"remote": True},
                        {"shortcuts": {"unknown": "F2"}}, {"history": "true"}):
            with self.assertRaises(Invalid):
                assistance(invalid)


@unittest.skipUnless(shutil.which("cc") and Path("/usr/bin/bash").exists(), "Bash and cc are required")
class BashTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.directory = Path(temp.name)
        shutil.copy(ROOT / "shell/assist.bash", cls.directory)
        subprocess.run([str(ROOT / "scripts/build_assistance.sh"), str(cls.directory / "assist.so")], check=True)

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        (self.home / ".bashrc").write_text("PS1='fixture$ '\n"
                                         "PROMPT_COMMAND='printf \"status:%s\\n\" \"$?\"'\n"
                                         "HISTCONTROL=ignorespace\nalias fixture_alias=true\nfixture_function() { :; }\n"
                                         "complete -W 'tab-target' fixture\nunset -f command_not_found_handle\n")
        self.parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.parent.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        self.addCleanup(self.parent.close)
        self.tty, slave = pty.openpty()
        args = ["setsid", "--ctty", "--", "/usr/bin/env", f"--chdir={self.home}", "--", "/usr/bin/bash",
                "--rcfile", str(self.directory / "assist.bash")]
        env = {"TERM": "xterm-256color", "PATH": "/usr/bin:/bin", "HOME": str(self.home),
               "HISTFILE": "/dev/null", "TERMSPACE_ASSIST_PID": str(os.getpid()), "TERMSPACE_ASSIST_HISTORY": "1"}
        actions = [(os.POSIX_SPAWN_DUP2, slave, fd) for fd in range(3)]
        actions.append((os.POSIX_SPAWN_DUP2, child.fileno(), 197))
        try:
            self.pid = os.posix_spawn("/usr/bin/setsid", args, env, file_actions=actions)
        finally:
            child.close()
            os.close(slave)
        self.addCleanup(self.close_child)
        self.frames = []
        self.output = bytearray()
        self.wait_for(lambda: self.edit("") is not None)

    def close_child(self):
        os.close(self.tty)
        os.waitpid(self.pid, 0)

    def pump(self, timeout=.03):
        for ready in select.select([self.parent, self.tty], [], [], timeout)[0]:
            if ready is self.parent:
                data, control, _, _ = self.parent.recvmsg(32768, socket.CMSG_SPACE(12))
                if data:
                    self.assertEqual(struct.unpack("3i", control[0][2])[:2], (self.pid, os.getuid()))
                    self.frames.append(data)
            else:
                self.output.extend(os.read(self.tty, 8192))

    def wait_for(self, predicate):
        stop = time.monotonic() + 3
        while time.monotonic() < stop:
            self.pump()
            if predicate():
                return
        self.fail("Timed out waiting for shell state")

    def edit(self, text):
        return next((frame.split(b"\0")[1] for frame in reversed(self.frames)
                     if frame.startswith(b"E\0") and frame.split(b"\0")[-2] == text.encode()), None)

    def write(self, value):
        os.write(self.tty, value)

    def test_buffer_replacement_is_guarded_and_does_not_execute(self):
        self.write(b"printf HELLO")
        self.wait_for(lambda: self.edit("printf HELLO"))
        seq = self.edit("printf HELLO")
        self.parent.send(seq + b"\0printf HELLO\n\0")
        self.parent.send(seq + b"\0printf HELLO_WORLD\0")
        self.wait_for(lambda: self.edit("printf HELLO_WORLD"))
        self.assertFalse(b"\r\nHELLO_WORLD" in self.output)
        self.frames.clear()
        self.write(b"\x1f")
        self.wait_for(lambda: self.edit("printf HELLO"))
        self.parent.send(self.edit("printf HELLO") + b"\0printf HELLO_WORLD\0")
        self.wait_for(lambda: self.edit("printf HELLO_WORLD"))
        self.write(b"\r")
        self.wait_for(lambda: b"HELLO_WORLDstatus:0" in self.output)
        self.parent.send(seq + b"\0printf STALE\0")
        for _ in range(6):
            self.pump()
        self.assertIsNone(self.edit("printf STALE"))

    def test_native_tab_failure_status_aliases_and_private_history(self):
        start = self.frames[0]
        self.assertIn(b"fixture_alias\0", start)
        self.assertIn(b"fixture_function\0", start)
        self.write(b"fixture ta\t")
        self.wait_for(lambda: self.edit("fixture tab-target "))
        self.write(b"\x15termspace_missing_program\r")
        self.wait_for(lambda: any(frame.startswith(b"P\x00127\0") and b"\0termspace_missing_program\0" in frame
                                  for frame in self.frames))
        self.assertIn(b"status:127", self.output)
        self.write(b" pwd\recho access_token=fixture-placeholder\rls -a\r")
        self.wait_for(lambda: any(frame.endswith(b"\0ls -a\0") and frame.startswith(b"P\0") for frame in self.frames))
        latest = next(frame for frame in reversed(self.frames) if frame.startswith(b"P\0"))
        self.assertNotIn(b"fixture-placeholder", latest)
        self.assertNotIn(b"\0pwd\0", latest.split(b"\0\0")[-1])

    def test_no_frames_while_reading_password_or_child_input(self):
        for command, prompt in ((b"read -s -p 'password> ' value\r", b"password> "),
                                (b"read -e -p 'readline> ' value\r", b"readline> "),
                                (b"/usr/bin/bash --norc -i\r", b"bash-5.2$ ")):
            self.write(command)
            self.wait_for(lambda: self.output.endswith(prompt))
            self.frames.clear()
            self.write(b"git sta")
            for _ in range(6):
                self.pump()
            self.assertIsNone(self.edit("git sta"))
            if command.startswith(b"read"):
                self.write(b"\r")
            else:
                self.write(b"\x15exit\r")
            self.wait_for(lambda: self.edit("") is not None)
