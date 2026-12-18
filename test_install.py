import os, pathlib, sys, tempfile, unittest
from unittest.mock import patch
import install


class InstallTests(unittest.TestCase):
    def test_install_and_uninstall_includes_antigravity_skill_and_agy_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / 'repo'
            home = pathlib.Path(tmp) / 'home'
            root.mkdir()
            home.mkdir()
            with patch('install.ROOT', root), \
                 patch('install.STATE', root / 'installation.json'), \
                 patch('install.pathlib.Path.home', return_value=home):
                files = install.planned()
                antigravity_skill = home / '.gemini/config/skills/agent-usage/SKILL.md'
                claude_skill = home / '.claude/skills/agent-usage/SKILL.md'
                codex_skill = home / '.codex/skills/agent-usage/SKILL.md'
                opencode_skill = home / '.config/opencode/skills/agent-usage/SKILL.md'
                devin_skill = (
                    home / 'AppData/Roaming/devin/skills/agent-usage/SKILL.md' if os.name == 'nt'
                    else home / 'Library/Application Support/devin/skills/agent-usage/SKILL.md' if sys.platform == 'darwin'
                    else home / '.config/devin/skills/agent-usage/SKILL.md'
                )
                self.assertIn(antigravity_skill, files)
                self.assertIn(claude_skill, files)
                self.assertIn(codex_skill, files)
                self.assertIn(opencode_skill, files)
                self.assertIn(devin_skill, files)
                skill_text = files[antigravity_skill]
                self.assertIn('name: agent-usage', skill_text)
                self.assertIn('Antigravity', skill_text)
                self.assertIn('agy', skill_text)
                self.assertIn('OpenCode Go', skill_text)
                self.assertIn('opencode-go', skill_text)
                self.assertIn('Devin', skill_text)
                self.assertIn('devin', skill_text)

                install.manage('install')
                self.assertTrue(antigravity_skill.is_file())
                self.assertTrue(opencode_skill.is_file())
                self.assertTrue(devin_skill.is_file())
                self.assertTrue((home / '.local/bin/agent-usage.cmd').is_file())
                self.assertIn(str(root / 'agent_usage.py'), (home / '.local/bin/agent-usage.cmd').read_text(encoding='utf-8'))

                install.manage('uninstall')
                self.assertFalse(antigravity_skill.exists())
                self.assertFalse(opencode_skill.exists())
                self.assertFalse(devin_skill.exists())
                self.assertFalse((root / 'installation.json').exists())


if __name__ == '__main__':
    unittest.main()
