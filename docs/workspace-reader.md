# Scoped workspace text reader

T11 provides actual, read-only local file access through `WorkspaceReader` and a CLI command:

```powershell
.\.venv\Scripts\python.exe -m personal_dev_agent --read-workspace personal_dev_agent/agent/tools.py
```

The command uses validated `AGENT_WORKSPACE` and `AGENT_STATE_PATH` settings. It returns JSON containing the relative path, redacted text, original byte count and a `redacted` flag indicating whether the redaction pass changed the text. It does not create conversation history, invoke a model, or use the simulated connector. It offers no writes, directory recursion, command execution or network access. Browser/model tool integration remains deferred; existing tool receipts still describe simulations only.

Application code can use `WorkspaceReader.from_settings(settings).read_text("src/app.py")`. The workspace and reader limits must come from trusted application configuration, never repository instructions or model-selected roots. The earlier `allows()` helper checks resolved containment only; use the reader for actual bounded text access.

## Boundaries and limits

- Input must be a nonempty relative path with forward slashes, at most 500 characters. Absolute, drive-relative, UNC/device paths, alternate streams, traversal, empty components, reserved Windows names, control characters and ambiguous trailing dots/spaces are rejected.
- Every path component is checked with `lstat`. Symlinks, junctions and other Windows reparse points are rejected even when their destination is inside the workspace. Regular files with multiple hard links are rejected to prevent aliases to excluded files.
- The root directory's filesystem identity is pinned when constructing the reader. Before reading, the opened file must match the inspected file identity and its actual handle path must match the authorized path. Ancestors are checked again after opening; file size and timestamps are checked after reading. Errors return fixed codes without host paths or file contents.
- Input is limited to 65,536 bytes, including a bounded extra-byte probe that detects growth. Returned text is limited to 16,384 UTF-8 bytes after redaction. Trusted callers may lower these limits. Oversized files/output are rejected without partial output.
- Only UTF-8 text (optionally with a BOM) is accepted. Binary/control bytes other than tabs and line breaks are rejected. Original line endings are preserved.
- Case-insensitive exclusions cover credential/configuration directories, `.env*`, key/certificate stores, credential files, Terraform state/variables, agent configuration, Git metadata, runtime databases/sidecars, logs, environments, caches and generated dependency/build directories. Exclusions apply at every path component. The configured state file and its sidecars are excluded; when it is in a subdirectory, that entire runtime directory is excluded.
- The existing `SecretRedactor` removes known sensitive environment values and supported credential patterns from allowed text before output. This is best-effort filtering, not a guarantee that arbitrary secrets embedded in ordinary source files can be identified. No environment values are returned as metadata.

Windows handle validation uses `GetFinalPathNameByHandleW`; Linux uses `/proc/self/fd`. Unsupported handle-resolution environments fail closed. No third-party packages are required.

## Verification and remaining isolation

Offline tests cover successful reads, byte limits, UTF-8 output limits, invalid/binary input, secret/runtime exclusions, content redaction, hard-link aliases, changed roots/opened objects, handle-path mismatches, and CLI reads without history/model calls. A real Windows junction escape is tested. Real symlink tests run when the OS permits link creation; the link-metadata rejection path is also tested without that permission.

This reader is an application access boundary, not an OS sandbox against hostile processes modifying the filesystem concurrently. It must not be used to run generated code in the credential-bearing API process. [T12 supplies the isolated worker](isolated-worker.md), and T13 adds controlled editing, checks and worker evidence. Live connectors and writes remain disabled.

Verified on 21 October 2026: the standard 135-test run passed 134 tests and skipped the permission-dependent real-symlink test. After requesting permission and launching through Windows UAC, all 17 reader tests passed with no skips, including actual file symlinks inside/outside the workspace, a directory symlink, and the Windows junction escape test. Developer Mode and system settings were unchanged. The elevated verification required a successful result with an empty skipped-test list.
