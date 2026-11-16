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

## Banked resets

List inventory without redeeming anything:

```powershell
agent-usage --json resets claude
agent-usage --json resets codex
```

Preview a specific reset (the default never redeems):

```powershell
agent-usage --json reset claude --kind weekly
agent-usage --json reset claude --kind fable
agent-usage --json reset codex --kind full
```

To actually spend a banked reset, add `--execute --request-id <UUID>`. In PowerShell:

```powershell
$requestId = [guid]::NewGuid().ToString()
agent-usage --json reset claude --kind fable --execute --request-id $requestId
```

Generate one UUID per intended redemption. Keep it when retrying the same invocation: the local journal refuses to send it twice, even after a timeout. A fresh UUID permits a new attempt, which can spend another reset. Never generate a fresh ID simply because a response was lost. Inspect usage and banked inventory first. Reads, dry runs, and ordinary usage never send a redemption request. No command buys resets or usage credits.

### Claude reset scope and authentication

The implementation was verified against the request code embedded in the installed Claude Code 2.1.325 executable and live, read-only inventory/profile responses. Despite the public help article describing redemption through the apps, this installed CLI contains an internal `cedar_ember` reset protocol. The adapter uses these same endpoints on the fixed HTTPS origin `https://api.anthropic.com`:

- `GET /api/oauth/usage?cedar_ember=1&skip_spend=1`: grants, scope, expiry, and current usability.
- `GET /api/oauth/profile`: resolves the organization from the active bearer immediately before a claim; it does not use cached account identifiers.
- `POST /api/organizations/{organization}/reset_rate_limits`: `program=cedar_ember`, the selected `grant_id`, and the caller's UUID as `request_id`.

The existing access token is read from `~/.claude/.credentials.json` (or `CLAUDE_CONFIG_DIR`). Tokens and profile/organization identifiers stay in memory. No refresh token is used, saved, or copied. Expired credentials require refreshing through Claude Code. Redirects are refused so a bearer cannot be forwarded to another origin. HTTP errors are sanitized. These endpoints are internal and can change; missing or unfamiliar required fields fail closed.

`weekly` selects grants explicitly clearing `seven_day`, including any additional windows the grant says it clears. `fable` requires `gives_back_weekly=true` and `seven_day_overage_included` without a full `seven_day` clear. It gives back the part of weekly usage spent on Fable; it does not erase other models' weekly usage. Five-hour effects are taken from the selected grant's explicit scope, not assumed. Expired, paused, or unusable grants cannot be redeemed. Among matching usable grants, the earliest expiry is selected. One type never falls back to the other. Unknown grant scopes are rejected. No percent-based estimate of the Fable refund is made.

### Codex and verification

Codex inventory comes from the existing app-server's `account/rateLimits/read` response. Redemption uses `account/rateLimitResetCredit/consume` with the UUID as `idempotencyKey`; the backend chooses the credit. `full` means the main allowances covered by the provider's banked reset, which can include a five-hour window on other plans. It does not request a purchased reset.

A project-local exclusive lock prevents simultaneous reset commands through this installation. A crash can leave `cache/reset.lock`; inspect usage before removing that lock. `cache/reset-attempts/` records only provider, kind, timestamps, and sanitized outcome; the caller's UUID is its filename. No account or grant IDs or raw responses are persisted. All cache files are ignored by git. Keep this journal if moving the installation. Multiple independent checkouts do not share the lock or journal.

Pacing history is invalidated before redemption, including when its outcome is uncertain. A reset generation marker prevents pre-reset observations from being used after concurrent usage queries. After an acknowledged response, the provider's usage is read again and returned as `usage_after`; it may lag or be unknown, and does not cause a second redemption. Never infer success solely from a percentage dropping.

Live verification exercised inventory and dry runs for Claude weekly/Fable and Codex full. Thirty-two synthetic tests cover parsing, exact scope selection, rejected flags, expiry, redirects, duplicate attempts, concurrent locking, mocked claims, timeout handling, and post-reset usage. Real redemption was deliberately not exercised because it spends a banked reset irreversibly.

Protocol references: [Claude reset semantics](https://support.claude.com/en/articles/17007452-what-is-a-limit-reset), [Codex app-server](https://learn.chatgpt.com/docs/app-server).
