# Agent Usage

Python 3.11+, standard library only. Run `agent-usage` for text or `agent-usage --json` for agents. Claude, Codex, Antigravity, OpenCode Go, and Grok Build query their installed CLIs directly with their existing logins; Devin (which has no non-interactive quota CLI command) and Claude banked resets call their provider's fixed HTTPS origin in memory using the installed CLI's local credential file with redirects refused.

## Sources

Verified with Claude Code 2.1.325 and Codex 0.169.0 on Windows:

- Claude: `claude -p --no-session-persistence /usage` returns percentages and reset dates in plain text, including weekly all-model and Fable windows. This works without a terminal. The parser accepts verified window labels and fails closed on changed formats. The CLI fetches usage using its own login. No model prompt is required.
- Codex: `codex app-server --stdio` accepts `initialize`, `initialized`, then `account/rateLimits/read`. This structured CLI interface supplies the limit percentages/reset times needed from interactive `/status`, without scraping its account details. The installed CLI generated the schema used to verify this request. We select only percentage/window/reset fields, and discard account metadata and credits. No model turn or agent session is started.

- Antigravity: For individual Google AI subscriptions, Google moved Gemini CLI usage to Antigravity. Use `agy` 1.5.14 or later and sign in with your Google AI subscription. On Windows, the tool looks on PATH, in the standard Antigravity CLI install directory, and in T3 Code's active Antigravity CLI installation (`T3CODE_HOME` or `~/.t3`). When invoked from inside an Antigravity/ACP session, it strips nested `ANTIGRAVITY_*`, `AGY_ACP_*`, and ACP-only `GEMINI_HOME` variables so `agy` reads the user's CLI login. It queries `agy -p /usage --output-format json`, fails fast without leaking OAuth output if sign-in is required, and reports five-hour and weekly quota by model group, converting remaining quota into percent used. When Antigravity omits a reset time, the tool shows the percentage with an unknown reset and pace. [Antigravity CLI setup](https://antigravity.google/docs/getting-started) · [Google's Gemini CLI transition](https://developers.googleblog.com/an-important-update-transitioning-gemini-cli-to-antigravity-cli/)

- OpenCode Go: Verified with OpenCode CLI 2.4.5 on Windows. It queries `opencode api --standalone GET /api/experimental/usage/limits` using the installed CLI's existing OpenCode Console sign-in (with `--standalone` so an older background service cannot return 404). On Windows, when `opencode` resolves to an npm `.cmd` shim, the tool invokes the bundled `opencode.exe` directly so timeouts terminate cleanly, and falls back to `~/.opencode/bin/opencode.exe` if not on PATH. It reports the 5-hour rolling (`5h`), weekly (`weekly`), and monthly (`monthly`, variable calendar length) Go meters, marks `limited: true` meters as `exhausted`, and discards workspace identifiers, URLs, and Console budget metadata. When OpenCode is not signed in or the workspace has no active Go subscription, the provider reports `unknown` with a sanitized reason.

- Devin: Verified against Devin CLI 3000.16.16 on Windows. Because `devin` only displays quota inside its interactive `/usage` REPL command, the adapter calls the same `POST https://server.codeium.com/exa.seat_management_pb.SeatManagementService/GetUserStatus` JSON endpoint embedded in the CLI, reading `windsurf_api_key` in memory from Devin's `credentials.toml` (`%APPDATA%\devin\credentials.toml` on Windows, `~/Library/Application Support/devin/credentials.toml` on macOS, or `$XDG_CONFIG_HOME/devin/credentials.toml` / `~/.config/devin/credentials.toml` on Linux). The origin is pinned to `https://server.codeium.com`, custom server URLs are rejected, redirects are refused, response size is capped, and all account/PII fields are discarded. It converts `dailyQuotaRemainingPercent` and `weeklyQuotaRemainingPercent` into percent used for `daily` (1440 min) and `weekly` (10080 min) windows, honors `hideDailyQuota`/`hideWeeklyQuota`, handles proto3 omitted-zero remaining quota when `BILLING_STRATEGY_QUOTA` provides a reset timestamp, and fails closed on unfamiliar schemas or non-quota plans.

- Grok Build: Queries `grok usage --json` (checking PATH and `~/.grok/bin/grok(.exe)`) using the installed CLI's existing login. It parses `usedPercent`, `period` (`session`/`5h`, `daily`, `weekly`, `monthly`), and optional ISO-8601 `resetsAt`, and fails closed when status is not `ok` or fields are invalid.

The original implementation overlooked interactive commands after inspecting only top-level help. Its local-log reader remains in the source for fixture tests, but normal execution now queries live sources. Missing or failed results remain unknown. Raw CLI output, responses, credentials, and errors are never logged or persisted. Claude calls time out after 90 seconds, Codex after 30 seconds plus bounded process cleanup, Antigravity after 20 seconds plus a five-second version check, OpenCode Go after 25 seconds, Devin after 15 seconds, and Grok Build after 20 seconds. Calls run concurrently. The CLI itself may maintain normal internal state; this tool does not edit its configuration.

Percentages, reset times, and observation times only are cached in this checkout at `cache/observations.json`. Pace uses observations for the same provider, named window, and reset spanning 60 seconds to one hour. It extrapolates the percentage slope; rounded values and bursty parallel usage make this approximate. The first observation reports unknown pace. No subscription duration is used to invent an elapsed-window rate. Account switches cannot be detected without identifiers: clear this cache after switching subscriptions. Concurrent writers may lose an observation; replacements are atomic so readers see complete JSON.

Reset dates without a year use the next matching date. IANA timezone data is used when present. On Windows without it, Europe/Prague is accepted only when the configured Windows timezone is Central Europe Standard Time; date-specific local DST conversion is then used. Unsupported timezones fail closed.

## Global installation

`python agent_usage.py install` creates CMD and Bash launchers in the existing user PATH directory `~/.local/bin`, and a discoverable `agent-usage` skill in `~/.claude/skills`, `~/.codex/skills`, `~/.gemini/config/skills` (Antigravity), `~/.config/opencode/skills` (OpenCode), and Devin's global skills directory (`%APPDATA%\devin\skills` on Windows, `~/Library/Application Support/devin/skills` on macOS, `~/.config/devin/skills` on Linux). Existing sessions may need restarting to discover skills; shell access can run the command immediately from any project. Shell permission policies apply. Keep this checkout in place.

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

## License

Licensed under the [MIT License](LICENSE).
