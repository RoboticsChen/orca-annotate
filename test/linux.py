"""Run with /usr/bin/python3 -B test/linux.py on Linux with PyGObject."""
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from helper import linux as helper


class LinuxAnnotations(unittest.TestCase):
    def test_popup_stays_near_pointer_at_monitor_edge(self):
        area = SimpleNamespace(x=-960, y=32, width=960, height=568)
        x, y = helper.position(area, -3, 597, 340, 155)
        self.assertEqual((x, y), (-344, 430))

    def test_chat_colors_follow_orca(self):
        with patch.object(helper.Atspi, "Text") as text:
            text.get_attribute_run.return_value = ({"bg-color": "41,46,54", "fg-color": "213,220,226"}, 0, 1)
            self.assertEqual(helper.chat_palette(Mock()), ("#292e36", "#d5dce2"))

    def test_focus_change_cancels_paste(self):
        connection, window = Mock(), Mock()
        connection.get_input_focus.return_value.focus = Mock()
        self.assertFalse(helper.paste_into(connection, window))
        window.send_event.assert_not_called()

    def test_duplicate_comments_do_not_overwrite_or_escape(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(helper, "ZH", True), \
                patch.object(helper, "NOTES", Path(directory)):
            comment = "../请说明@原因"
            first = helper.save(comment, helper.note("原文", comment))
            second = helper.save(comment, helper.note("新内容", comment))
            self.assertEqual(first.parent, Path(directory))
            self.assertEqual(second.name, "批注 ..／请说明＠原因 2.md")
            self.assertEqual(first.read_text(), "我在对话里选中了这一段：\n\n> 原文\n\n我的批注：\n\n../请说明@原因\n")
            self.assertIn("> 新内容", second.read_text())


if __name__ == "__main__":
    unittest.main()
