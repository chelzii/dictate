"""The same composer may survive a change of chat. Never rely on text alone."""
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from dictate.platforms.linux import desktop


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.frame = Mock()
        self.editor = Mock()
        self.editor.get_name.return_value = '示例'
        self.editor.get_n_selections.return_value = 0
        self.editor.get_character_count.return_value = 0
        self.editor.get_caret_offset.return_value = 0
        self.row = Mock(path='/row-1')
        self.row.get_name.return_value = '示例 最新内容'
        self.chats = Mock(path='/list')
        self.chats.get_child_count.return_value = 1
        self.chats.get_child_at_index.return_value = self.row
        self.chats.get_name.return_value = '会话'
        self.chats.get_role.return_value = 'list'
        spi = Mock()
        spi.Text.get_text.return_value = ''
        self.spi = spi
        def install(patcher):
            patcher.start()
            self.addCleanup(patcher.stop)

        install(patch.multiple(desktop, create=True, Atspi=spi, State=Mock(),
                                         Role=SimpleNamespace(LIST='list')))
        install(patch.object(desktop, 'controls', return_value=[self.chats]))
        install(patch.object(desktop, 'has', return_value=True))
        install(patch.object(desktop, 'editable', return_value=True))
        self.snapshot = desktop.Snapshot(self.frame, self.editor, True, True)

    def test_other_recipient_reuses_same_control(self):
        self.editor.get_name.return_value = '另一人'
        self.assertFalse(self.snapshot.insert('test'))
        self.editor.insert_text.assert_not_called()

    def test_same_display_name_different_row(self):
        self.row.path = '/row-2'
        self.assertFalse(self.snapshot.insert('test'))
        self.editor.insert_text.assert_not_called()

    def test_unselected_conversation(self):
        self.chats.get_child_count.return_value = 0
        self.assertFalse(self.snapshot.insert('test'))
        self.editor.insert_text.assert_not_called()

    def test_preview_changed_in_original_chat(self):
        self.row.get_name.return_value = '示例 收到新消息'
        self.spi.Text.get_text.side_effect = ['', '好😀ABC', '好😀ABC']
        self.assertTrue(self.snapshot.insert('好😀ABC'))
        self.editor.insert_text.assert_called_once_with(0, '好😀ABC', 6)

    def test_editor_reverts_text_after_returning_success(self):
        self.spi.Text.get_text.side_effect = ['', 'test', '']
        self.assertFalse(self.snapshot.insert('test'))
        self.editor.insert_text.assert_called_once()

    def test_same_chat_draft_changed(self):
        self.spi.Text.get_text.return_value = '新草稿'
        self.assertFalse(self.snapshot.insert('test'))
        self.editor.insert_text.assert_not_called()
