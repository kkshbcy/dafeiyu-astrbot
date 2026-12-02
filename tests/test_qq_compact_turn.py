import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest


module = Path(__file__).parents[1] / "plugin/astrbot_plugin_dsh_companion/qq_compact.py"
spec = importlib.util.spec_from_file_location("qq_compact", module)
compact = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compact)


class CompactGroupTurnTest(unittest.TestCase):
    def test_history_is_bounded_and_never_leaks_later_messages(self):
        def row(id, text, role="user"):
            return SimpleNamespace(id=id, sender_id="u1", sender_name="群友",
                                   content={"type": role, "message": [{"type": "plain", "text": text}]})
        rows = [row(i, str(i) * 700) for i in range(1, 100)]
        rows.extend([row(100, "当前问题"), row(101, "另一个人的下一条")])
        result = compact.group_history(rows, 100)
        self.assertTrue(result)
        self.assertEqual(result[-1]["id"], 99)
        self.assertNotIn("另一个人的下一条", str(result))
        self.assertLessEqual(len(result), 20)
        self.assertLessEqual(sum(len(r["text"]) for r in result), 2200)
        self.assertEqual(compact.group_history(reversed(rows), 100), result)
        self.assertEqual(compact.group_history(rows, None), [])

    def test_memory_is_separated_and_bounded_without_removing_unrelated_context(self):
        memories = "\n\n".join(f"记忆 #{i} / Memory #{i} (Importance: 0.80)\n" + str(i)*850
                               for i in range(1, 6))
        block = "<RAG-Faiss-Memory>\n" + memories + "\n</RAG-Faiss-Memory>"
        instruction, recalled = compact.separate_memory("角色卡\n" + block + "\n关系规则", [block])
        self.assertIn("角色卡", instruction)
        self.assertIn("关系规则", instruction)
        self.assertNotIn("RAG-Faiss", instruction)
        self.assertEqual(len(recalled), 3)
        self.assertLessEqual(sum(map(len, recalled)), 1500)
        self.assertNotIn("4444", str(recalled))

    def test_unavailable_astrbot_skill_index_is_dropped_but_live_rules_remain(self):
        system = ("固定角色\n\n## Skills\n\nYou have specialized skills and paths.\n\n"
                  "### Available skills\n\nFile: `/private/example`\n\n### Skill rules\n\n"
                  "7. **Failure handling** — Continue.\n\n【保护隐私】\n保持角色口吻。")
        instructions, _ = compact.separate_memory(system, [])
        self.assertNotIn("/private/example", instructions)
        self.assertIn("固定角色", instructions)
        self.assertIn("保护隐私", instructions)
