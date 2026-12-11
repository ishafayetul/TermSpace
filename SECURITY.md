# Security and threat model

TermSpace is a native terminal emulator. It is not a sandbox. Commands run with the shell user's permissions. The user's shell configuration, local applications, desktop session, kernel, and Ubuntu dependencies are part of the trusted computing base.

| Boundary | Threat | Control |
| --- | --- | --- |
| CLI and local paths | Option and command injection | Only local launch operations, validated directories, absolute executable paths and structured argv |
| Terminal and SSH output | Malicious titles, window manipulation, clipboard access or link activation | VTE parser, sanitized plain text, no window-control callbacks, OSC 52 regression checks, hyperlinks off by default |
| Clipboard | Invisible controls or pasted lines execute commands | Capture terminal paste routes, preview escaped controls, user choice, native bracketed paste |
| Imported workspaces | Code, environment or trust injection and resource exhaustion | Bounded strict JSON, validated layout, default shell substitution, command stripping and import review |
| Imported themes | Executable configuration, remote resources and unsafe file paths | Bounded, versioned JSON allowlist, validated colors and font names, descriptor-relative paths with no symlink components |
| Local settings | Symlink substitution, corruption and concurrent lost updates | Descriptor-relative storage, ownership and mode checks, exclusive lock, atomic replacement |
| Profiles | Executable, arguments and environment can change process behavior | Local profile edits require review, imports cannot select custom profiles, validate override names, keep secrets out |
| Startup commands | Unintended execution | One-time consent shows exact text, pane and working directory, skip by default and on CLI launch |
| Process lifecycle | Terminating unrelated processes | VTE-owned child watch and PTY closure, conservative close confirmation, no PID-based termination |
| Privilege and network | Unexpected elevation or data disclosure | Refuse root GUI, no application server, telemetry, credential collection or updater |
| Supply chain | Vulnerable or compromised libraries | Use Ubuntu packages and its standard security updates |
| Notebook preview | Malicious Markdown, remote media and links | GTK plain text and local styling without browser, network, or command execution capabilities |
| Notebook writes and backups | Lost edits, path traversal or accidental disclosure | Stable validated IDs, revision checks, private descriptor-relative paths, bounded JSON, atomic replacement, and previous-file recovery |
| Terminal-to-Notebook capture | Terminal control sequences or accidentally saved credentials | Explicit selection, control sequence removal, local credential detection, and review with optional redaction before write or export |
| Notebook command insertion | Unintended terminal execution | Explicit review, verified empty Bash prompt, authenticated Readline edit with no PTY keystrokes, and copy fallback |

Detached jobs can outlive their terminal. A same-user attacker, hostile shell startup files or a compromised desktop can bypass application controls. A working directory can influence shell hooks and developer tools. Only import workspaces from sources you are willing to review. Clipboard contents, terminal output, commands, and environment values are not written to diagnostics. Explicit configuration and exported workspaces can contain private paths and authored commands.

## Updates and reporting

The supported release is TermSpace 1.1.0 on Ubuntu 24.04 LTS. Use Ubuntu's security updates for Python, GTK, PyGObject, and VTE, and install TermSpace updates from [GitHub Releases](https://github.com/ishafayetul/TermSpace/releases). The Debian package requires at least VTE `0.76.0-1ubuntu0.1`, the Noble build containing the window-handling fix in [USN-6833-1](https://ubuntu.com/security/notices/USN-6833-1).

Use the private reporting option on the [GitHub Security page](https://github.com/ishafayetul/TermSpace/security/advisories) when available. Otherwise, open a [GitHub issue](https://github.com/ishafayetul/TermSpace/issues) asking for a private reporting channel and omit vulnerability details from it. In a private report, include TermSpace, Ubuntu, GTK and VTE versions, the impact, and steps using synthetic data. Keep shell history, credentials, and private workspace files out of reports.

## Verified baseline

Noble's VTE 0.76.0 maintains the terminal escape parser. The upstream OSC 52 handler is a no-op for X selection operations, and the development runtime passed the PTY query and X11 write regression checks. Recheck new VTE versions before widening platform support. See the [upstream handler](https://github.com/GNOME/vte/blob/0.76.0/src/vteseq.cc) and the [test record](docs/TESTING.md).

Private application paths reject symlink components. Local configurations and shell profiles can influence behavior by design. Keep credentials out of environment overrides and startup scripts, and treat explicitly exported JSON as private if it contains sensitive details. The UI displays startup scripts for one-time consent and supplies them to the configured shell as command arguments.

Notebook files, exports and previous versions can contain confidential plaintext. Credential detection covers common patterns and may miss sensitive text. Reference a credential manager from service notes and handle backups as private data. Custom templates allow only a schema version, name, section titles and predefined types. Template imports and note previews cannot run Notebook content or open URLs.

## Command assistance

| Boundary | Threat | Control |
| --- | --- | --- |
| Shell → pane | Spoofed prompt, exit or editable buffer via arbitrary program output | The application reads Linux process credentials from an unnamed socketpair and matches them to the VTE child. VTE output and OSC sequences have no assistance protocol role. |
| Pane → shell | Accidental or stale edits, application keys intercepted by an inactive pane | The adapter validates the TermSpace process, foreground shell, unique editor snapshot, exact buffer and end cursor. TermSpace checks window and pane focus. Linux closes the shell endpoint on exec. |
| Candidate data | Shell operators, escape characters, hidden Unicode controls, unsafe filename characters, privilege changes | Conservative command grammar, plain GTK text rendering, quoting of literal paths, control-byte checks at both ends and exclusions for sensitive or dangerous forms. The adapter inserts text with Readline and sends no PTY keystrokes. |
| Bash history | Disclosure of credentials or private arguments, separate history storage | The adapter considers only an allowlist of fixed read-only forms from the shell's bounded recent history. TermSpace writes neither command history nor its suggestion cache to disk. |
| Completion providers | Running arbitrary shell code or using network services | Built-in metadata, bounded local filesystem scans and no application calls to dynamic shell completion code. Known nonlocal and automount paths are skipped. Tab remains the shell's native action. |

The threat model trusts the local shell executable, shell startup files and code the user elects to run in the shell itself. Code already executing inside that Bash process has the same access as the adapter. Privileged and same-user local attackers capable of controlling these processes are outside the boundary. SSH, tmux/screen, application readers and unsupported prompt states have no integration. Status and syntax checks reduce false positives, although a nonzero status can have causes unrelated to the proposed correction and local aliases can override a tool's syntax. The privacy filters are conservative heuristics for live commands and filenames. A short opaque credential can be indistinguishable from ordinary text. Mount checks use snapshots of Linux mount metadata and cannot guarantee isolation against concurrent filesystem remounts or path replacement. The operating system and filesystem remain responsible for access permissions.
