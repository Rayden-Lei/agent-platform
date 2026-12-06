"""CSV 导出的公共规则：UTF-8 BOM、单元格转义、防公式注入。

各导出接口（运行记录、审计日志、知识库……）必须用同一套规则，否则同一个值在不同导出里
转义方式不同，Excel 打开时有的正常、有的被当公式执行。
"""
from decimal import Decimal

# UTF-8 BOM：Excel 打开不带 BOM 的 CSV 会把中文按本地编码解释成乱码
CSV_BOM = "\ufeff"

# Excel / WPS 把以这些字符开头的单元格当公式解释；制表符与回车也会被吃掉后继续解析后面的内容
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value) -> str:
    """单个 CSV 单元格：先防公式注入，再按 CSV 规则加引号。

    - 以 `=` / `+` / `-` / `@` / 制表符 / 回车开头时前面加单引号，Excel 不会当公式执行；
    - 含逗号、引号、回车、换行时整体加双引号，内部引号加倍；
    - 数字（int / float / Decimal，布尔除外）原样输出：负数以 `-` 开头但不是公式，加了单引号 Excel 会当文本、没法求和。
    """
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return str(value)
    text = "" if value is None else str(value)
    if text[:1] in _FORMULA_PREFIXES:
        text = "'" + text
    if any(ch in text for ch in (",", '"', "\n", "\r")):
        text = '"' + text.replace('"', '""') + '"'
    return text


def csv_line(values) -> str:
    """一行 CSV：逐格转义后用逗号连接，行尾补换行。"""
    return ",".join(csv_cell(v) for v in values) + "\n"
