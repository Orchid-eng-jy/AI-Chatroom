"""Read-only, permission-scoped global message search."""
import unicodedata


def search_messages(db, user_id, keyword, limit=60):
    if not isinstance(keyword, str) or not 1 <= len(keyword.strip()) <= 200:
        raise ValueError('搜索关键词长度应为 1～200 个字符')
    tokens = list(dict.fromkeys(unicodedata.normalize('NFKC', keyword).casefold().split()))[:8]
    sql = """SELECT m.*, s.username AS sender_username,
             s.display_name AS sender_display_name,
             CASE WHEN m.conversation_type='group' THEN 'group:'||m.group_id
                  WHEN m.sender_id=? THEN 'dm:'||m.target_user_id ELSE 'dm:'||m.sender_id END AS conversation_id,
             CASE WHEN m.conversation_type='group' THEN g.name
                  WHEN m.sender_id=? THEN p.display_name ELSE s.display_name END AS conversation_name
             FROM messages m JOIN users s ON s.user_id=m.sender_id
             LEFT JOIN users p ON p.user_id=m.target_user_id
             LEFT JOIN groups g ON g.group_id=m.group_id
             WHERE ((m.conversation_type='private' AND (m.sender_id=? OR m.target_user_id=?))
               OR (m.conversation_type='group' AND EXISTS
                 (SELECT 1 FROM group_members gm WHERE gm.group_id=m.group_id AND gm.user_id=?)))"""
    values = [user_id] * 5
    for token in tokens:
        sql += " AND CASEFOLD(m.content) LIKE ? ESCAPE '\\'"
        values.append('%' + token.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%')
    sql += ' ORDER BY m.created_at DESC,m.rowid DESC LIMIT ?'
    values.append(max(1, min(int(limit), 120)))
    with db.connection() as conn:
        conn.create_function('CASEFOLD', 1, lambda value: unicodedata.normalize('NFKC', value or '').casefold(), deterministic=True)
        rows = [dict(row) for row in conn.execute(sql, values)]
    for row in rows:
        if row['message_type'] == 'anonymous':
            row['style'] = None
            row['sender_id'] = user_id if row['sender_id'] == user_id else 'anonymous'
            row['sender_username'] = row.get('anonymous_name') or '匿名'
            row['sender_display_name'] = row['sender_username']
        if row['sender_id'] != user_id:
            row['client_request_id'] = None
    return rows
