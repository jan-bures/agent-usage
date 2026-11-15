# Agent Usage

Python 3.11+, standard library only. Run `agent-usage` for text or `agent-usage --json` for agents. It queries the installed CLIs directly, with their existing login; it never reads credentials or makes direct HTTP requests.

## Sources

Verified with Claude Code 2.1.325 and Codex 0.169.0 on Windows:

- Claude: `claude -p --no-session-persistence /usage` returns percentages and reset dates in plain text, including weekly all-model and Fable windows. This works without a terminal. The parser accepts verified window labels and fails closed on changed formats. The CLI fetches usage using its own login. No model prompt is required.
- Codex: `codex app-server --stdio` accepts `initialize`, `initialized`, then `account/rateLimits/read`. This structured CLI interface supplies the limit percentages/reset times needed from interactive `/status`, without scraping its account details. The installed CLI generated the schema used to verify this request. We select only percentage/window/reset fields, and discard account metadata and credits. No model turn or agent session is started.

The original implementation overlooked interactive commands after inspecting only top-level help. Its local-log reader remains in the source for fixture tests, but normal execution now queries the CLIs. Missing or failed CLI results remain unknown. Raw CLI output and errors are never logged or persisted. Claude calls time out after 90 seconds; Codex after 30 seconds plus bounded process cleanup. Calls run concurrently. The CLI itself may maintain normal internal state; this tool does not edit its configuration.

Percentages, reset times, and observation times only are cached in this checkout at `cache/observations.json`. Pace uses observations for the same provider, named window, and reset spanning 60 seconds to one hour. It extrapolates the percentage slope; rounded values and bursty parallel usage make this approximate. The first observation reports unknown pace. No subscription duration is used to invent an elapsed-window rate. Account switches cannot be detected without identifiers: clear this cache after switching subscriptions. Concurrent writers may lose an observation; replacements are atomic so readers see complete JSON.

Reset dates without a year use the next matching date. IANA timezone data is used when present. On Windows without it, Europe/Prague is accepted only when the configured Windows timezone is Central Europe Standard Time; date-specific local DST conversion is then used. Unsupported timezones fail closed.

## Global installation

`python agent_usage.py install` creates CMD and Bash launchers in the existing user PATH directory `~/.local/bin`, and a discoverable `agent-usage` skill in both `~/.claude/skills` and `~/.codex/skills`. Existing sessions may need restarting to discover skills; shell access can run the command immediately from any project. Shell permission policies apply. Keep this checkout in place.

No existing user config is edited. The installer refuses existing files and records their prior absence in `backups/absent-files.json`. `installation.json` records generated contents. Both stay inside the project and are ignored by git. `agent-usage uninstall` removes generated files after checking they are unchanged.

Both a Claude Code session (Bash) and a Codex session (PowerShell) successfully invoked the global launcher during initial integration. The corrected data sources were also exercised directly. No GitHub repository or remote is required.

## Validation

`python -m unittest -v` uses synthetic fixtures covering local snapshots, CLI usage parsing, private-field exclusion, invalid fields, missing resets, and changed formats.
