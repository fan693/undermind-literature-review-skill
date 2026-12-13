"""Guard the instructions that the agent and the installed plugin actually read."""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ExistingBrowser(unittest.TestCase):
    def test_plugin_attaches_to_a_running_browser(self):
        servers = json.loads((ROOT / ".mcp.json").read_text())["mcpServers"]
        entry = servers["chrome-devtools"]
        self.assertEqual(entry["command"], "npx")
        self.assertEqual(entry["args"].count("--autoConnect"), 1)
        self.assertFalse(any(arg.startswith(("--userDataDir", "--isolated", "--headless",
                                               "--browserUrl", "--wsEndpoint", "--executablePath"))
                             for arg in entry["args"]))

    def test_entry_points_require_the_existing_library_tab(self):
        for path in ("SKILL.md", "skills/undermind-literature-review/SKILL.md"):
            with self.subTest(path=path):
                entry = (ROOT / path).read_text()
                self.assertIn("日常 Chrome", entry)
                self.assertIn("已登录", entry)
                self.assertRegex(entry, r"不要[^。\n]*浏览器[^。\n]*标签")
        self.assertIn("不改原台账、不上传", (ROOT / "SKILL.md").read_text())

    def test_instructions_do_not_fall_back_to_opening_or_closing_tabs(self):
        steps = (ROOT / "references/operations.md").read_text()
        self.assertIn("--autoConnect", steps)
        self.assertIn('target="_blank"', steps)
        self.assertIn("同一 `pageId`", steps)
        self.assertIn("不能沿用失效的 ID", steps)
        self.assertIn("空列表记为零命中", steps)
        for path in [ROOT / "SKILL.md", *(ROOT / "references").glob("*.md")]:
            for sentence in re.split("[。\\n]", path.read_text()):
                if re.search(r"\b(?:new_page|close_page)\b", sentence):
                    self.assertRegex(sentence, r"不调用 `new_page` 或 `close_page`")
            self.assertNotRegex(path.read_text(), "关闭本次建|打开出版社新标签|自建检索标签")
