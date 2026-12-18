"""Install generated entry points; preserve unrelated files."""
import json,os,pathlib,sys
ROOT=pathlib.Path(__file__).resolve().parent
STATE=ROOT/'installation.json'
def planned():
    h=pathlib.Path.home()
    skill=(
        '---\n'
        'name: agent-usage\n'
        'description: Check local Claude, Codex, Antigravity (agy), OpenCode Go, and Devin subscription usage and pacing before scheduling agent work or when asked about agent quota.\n'
        '---\n'
        'Run `agent-usage --json` in the shell (or `agent-usage` for plain text).\n'
        '\n'
        'Display usage for all reported providers: **Claude**, **Codex**, **Antigravity (`agy`)**, **OpenCode Go (`opencode-go`)**, and **Devin (`devin`)**.\n'
        '- For each provider, list every window (including Antigravity model groups such as 5h and weekly buckets, OpenCode Go 5h/weekly/monthly windows, and Devin daily/weekly windows), percent used, reset time (or `unknown` if omitted), and pace/projected exhaustion.\n'
        '- `unknown` means no verified current data: report the returned `reason` (for example, if `agy`, `opencode`, or `devin` needs sign-in) and do not infer remaining quota.\n'
        '- `pace` is an estimate from recent observations, not a guarantee.\n'
    )
    devin_skill = (
        h/'AppData/Roaming/devin/skills/agent-usage/SKILL.md' if os.name=='nt'
        else h/'Library/Application Support/devin/skills/agent-usage/SKILL.md' if sys.platform=='darwin'
        else h/'.config/devin/skills/agent-usage/SKILL.md'
    )
    return {
        h/'.local/bin/agent-usage':'#!/bin/sh\nexec \"'+sys.executable.replace(chr(92),'/')+'\" \"'+str(ROOT/'agent_usage.py').replace(chr(92),'/')+'\" \"$@\"\n',
        h/'.local/bin/agent-usage.cmd':'@echo off\n"'+sys.executable+'" "'+str(ROOT/'agent_usage.py')+'" %*\n',
        h/'.claude/skills/agent-usage/SKILL.md':skill,
        h/'.codex/skills/agent-usage/SKILL.md':skill,
        h/'.gemini/config/skills/agent-usage/SKILL.md':skill,
        h/'.config/opencode/skills/agent-usage/SKILL.md':skill,
        devin_skill:skill,
    }
def manage(command):
    if command=='install':
        if STATE.exists(): raise SystemExit('Already installed; uninstall first')
        files=planned()
        if any(p.exists() for p in files): raise SystemExit('Refusing to overwrite an existing entry point')
        # All targets are absent: backup is an absence manifest, containing no user data.
        backup=ROOT/'backups/absent-files.json'; backup.parent.mkdir(exist_ok=True)
        backup.write_text(json.dumps([str(p) for p in files],indent=2),encoding='utf-8')
        STATE.write_text(json.dumps({str(p):v for p,v in files.items()},indent=2),encoding='utf-8')
        for p,v in files.items(): p.parent.mkdir(parents=True,exist_ok=True); p.write_text(v,encoding='utf-8')
        print('Installed; backup: '+str(backup))
    else:
        if not STATE.exists(): raise SystemExit('No installation manifest')
        files=json.loads(STATE.read_text(encoding='utf-8'))
        if any(pathlib.Path(p).exists() and pathlib.Path(p).read_text(encoding='utf-8')!=v for p,v in files.items()): raise SystemExit('Installed file changed; refusing to remove it')
        for p in files: pathlib.Path(p).unlink(missing_ok=True)
        STATE.unlink(); print('Uninstalled')
