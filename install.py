"""Install generated entry points; preserve unrelated files."""
import json,pathlib,sys
ROOT=pathlib.Path(__file__).resolve().parent
STATE=ROOT/'installation.json'
def planned():
    h=pathlib.Path.home()
    skill='---\nname: agent-usage\ndescription: Check local Claude and Codex subscription usage and pacing before scheduling agent work.\n---\nRun `agent-usage --json` in the shell. Unknown means no verified current data; do not infer remaining quota. Pace is an estimate from recent observations, not a guarantee.\n'
    return {h/'.local/bin/agent-usage':'#!/bin/sh\nexec \"'+sys.executable.replace(chr(92),'/')+'\" \"'+str(ROOT/'agent_usage.py').replace(chr(92),'/')+'\" \"$@\"\n',h/'.local/bin/agent-usage.cmd':'@echo off\n"'+sys.executable+'" "'+str(ROOT/'agent_usage.py')+'" %*\n',h/'.claude/skills/agent-usage/SKILL.md':skill,h/'.codex/skills/agent-usage/SKILL.md':skill}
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
