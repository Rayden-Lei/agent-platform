"""ILIKE 包含匹配的转义工具。

不转义时，用户输入的 `%` / `_` 会被当成 SQL 通配符：搜 "100%" 会捞回所有以 100 开头的行，
搜 "a_b" 会把 "axb" 也命中。这里的约定是**把用户输入当字面量**，由调用方负责拼 LIKE 模式。
"""


def contains_pattern(text: str) -> str:
    """把用户输入转成 ILIKE 的包含匹配模式，`%` / `_` / `\\` 按普通字符处理。

    **调用处必须带 `escape="\\\\"`**（Python 源码里写 `escape="\\"`），否则反斜杠本身
    又会被当成普通字符，转义反而失效。例：

        AuditLog.username.ilike(contains_pattern(q), escape="\\")

    返回形如 `%<转义后的文本>%`，两端固定带通配符，调用方不要再自己拼 `%`。
    """
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
