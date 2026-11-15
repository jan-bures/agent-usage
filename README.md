# Agent Usage

Python 3.11+ standard library only. `agent-usage` reports locally observed subscription limits; `agent-usage --json` is for agents. No network calls, credentials, account identifiers, or conversation text are returned or persisted.

## Sources and limits

Verified on Windows with Codex CLI 0.169.0 and Claude Code 2.1.325. Neither top-level help exposes a standalone usage command. Codex writes `event_msg` / `token_count` / `rate_limits` snapshots in `~/.codex/sessions/**/rollout-*.jsonl`. We inspect the 40 most recently modified rollouts, select the newest observation per window length, and only accept the default/codex bucket. Model-specific buckets are excluded. No account matching is attempted: after switching accounts, old snapshots may describe the previous subscription. Missing windows are unknown, not unlimited. This machine currently exposes only the weekly window.

Claude project transcripts contain `quotaLimits` rejections with reset times, but these do not establish a percentage. Claude therefore reports unknown. Recent transcript schemas and the absence of local debug/log directories were checked; this is not a claim that every Claude version lacks a source. No authenticated usage endpoint was called. Token counts and per-request costs are not subscription percentages.

Snapshots older than 15 minutes or past reset are unknown. Pace uses the earliest compatible observation within the preceding hour, at least 60 seconds apart, with the same reset and nondecreasing usage. It extrapolates that observed percentage slope from the latest observation. Rounded percentages and bursty parallel agents make this approximate. A zero slope means lasts until reset at that observed rate. Insufficient history means unknown. Run the CLI again before scheduling; it does not throttle agents itself.

Malformed complete JSONL records and changed required snapshot fields fail closed with a sanitized reason. An incomplete final line is ignored while the CLI appends. Historical files outside the 40-file bound are not validated.

## Global installation

From this checkout: `python agent_usage.py install`. The installer creates CMD and Bash launchers in the existing user PATH directory `~/.local/bin`, and a discoverable `agent-usage` skill in both `~/.claude/skills` and `~/.codex/skills`. No MCP daemon or dependencies are needed. Restart existing sessions to discover new skills. Any agent with shell access can immediately run `agent-usage --json`, from any project. Invoke the skill explicitly when planning usage. Shell permission policies still apply.

The installer refuses existing target files. `backups/absent-files.json` records their prior absence, and `installation.json` records generated content. These stay inside this checkout and are ignored by git. No existing user config is edited or copied. Keep this checkout in place because the launcher points here.

`agent-usage uninstall` removes generated files after checking that they are unchanged. Installation/uninstallation/reinstallation was exercised. Existing user settings and PATH are untouched.

## Tests

`python -m unittest -v` uses temporary synthetic JSONL fixtures: pace, zero slope, stale data, reset changes, invalid values, and absent records.

Live verification: a fresh Claude Code print session invoked the Bash launcher successfully; a Codex exec session invoked the PowerShell launcher successfully. The initial Codex read-only process launch was denied by Windows; a subsequent permitted execution succeeded. No persistent sandbox setting was changed.
