"""计算器的求值器：白名单 AST，逐节点算，每一步先估规模再算。

单独成文件是因为它与"怎么执行工具"无关，只是一个纯函数；内置工具目录（tools/builtin.py）与测试都直接用它。
"""
import ast
import operator
from typing import cast

# 计算器的资源上限（2026-09-25）：大整数运算在一次字节码里完成且持有 GIL，9**9**9 这类表达式会让整个后端进程停摆，
# 而绑了计算器的智能体，任何能对话的人都能诱导模型调用。所以逐节点求值，每步先估规模再算
CALC_MAX_EXPR_CHARS = 200  # 同时挡住超长乘法链与深嵌套括号（ast.parse 递归过深）
CALC_MAX_INT_BITS = 1024  # 整数中间结果上限，约 308 位十进制；浮点溢出 Python 自己会抛 OverflowError
CALC_MAX_EXPONENT = 1000
_CALC_BIN_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow}
_CALC_UNARY_OPS = {ast.USub: operator.neg, ast.UAdd: operator.pos}


def safe_eval(expr: str) -> int | float:
    """白名单求值：只允许整数、小数常量与 + - * / ** 运算，拒绝任意代码执行，也拒绝算不完的大数。

    不用 eval：逐节点递归求值，乘方先按"底数位数 × 指数"估结果大小，超限直接拒绝而不是算出来再判断。
    非法或超限一律抛 ValueError（除零抛 ZeroDivisionError、浮点溢出抛 OverflowError），由调用方转成工具错误。
    """
    if len(expr) > CALC_MAX_EXPR_CHARS:
        raise ValueError(f"表达式过长（上限 {CALC_MAX_EXPR_CHARS} 字符）")
    return _calc_node(ast.parse(expr, mode="eval").body)


def _calc_node(node: ast.AST) -> int | float:
    # type() 精确匹配：bool 是 int 的子类、复数与字符串常量都不放行（'a'*10**9 能吃掉 1GB 内存）
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return _calc_checked(cast(int | float, node.value))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _CALC_UNARY_OPS:
        return _CALC_UNARY_OPS[type(node.op)](_calc_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _CALC_BIN_OPS:
        left, right = _calc_node(node.left), _calc_node(node.right)
        if isinstance(node.op, ast.Pow):
            _calc_check_pow(left, right)
        return _calc_checked(_CALC_BIN_OPS[type(node.op)](left, right))
    raise ValueError("表达式仅支持数字与 + - * / **")


def _calc_check_pow(base: int | float, exponent: int | float) -> None:
    if abs(exponent) > CALC_MAX_EXPONENT:
        raise ValueError(f"指数过大（上限 {CALC_MAX_EXPONENT}）")
    if isinstance(base, int) and isinstance(exponent, int) and exponent > 0 and abs(base).bit_length() * exponent > CALC_MAX_INT_BITS * 2:
        raise ValueError("结果过大")


def _calc_checked(value: int | float | complex) -> int | float:
    if isinstance(value, complex):
        raise ValueError("结果不是实数")
    if isinstance(value, int) and value.bit_length() > CALC_MAX_INT_BITS:
        raise ValueError("结果过大")
    return value
