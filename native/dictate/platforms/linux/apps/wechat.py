"""Linux WeChat reuses a composer between conversations."""
import time


def matches(app, kind):
    return app in ('wechat', 'weixin') or kind in ('wechat', 'weixin')


def conversation(frame, editor, controls, has, Role, State):
    # Linux WeChat reuses its composer. Check both its recipient label and the
    # selected chat row. Its list also contains volatile previews, never store them.
    title = editor.get_name()
    if not title or not has(editor, State.MULTI_LINE):
        return None
    for node in controls(frame, time.monotonic() + .55):
        if node.get_role() != Role.LIST or node.get_name() not in ('会话', 'Chats', '聊天'):
            continue
        for idx in range(min(200, node.get_child_count())):
            row = node.get_child_at_index(idx)
            if not row:
                continue
            row.clear_cache()
            if has(row, State.SELECTED) and (row.get_name() or '').startswith(title):
                return title, node.path, row.path
    return None
