from __future__ import annotations

import ast
import math
import operator

from pydantic import BaseModel, Field

from app.tools.base import ToolSpec, register
from app.tools.result import fail, ok

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}

_FUNCS = {
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
    "fabs": math.fabs,
    "factorial": math.factorial,
    "gcd": math.gcd,
    "round": round,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
    "pow": pow,
}
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


class CalculatorArgs(BaseModel):
    expression: str = Field(
        description="数学表达式，如 (1+2)*3、sqrt(2)、2**10、log(e)；支持 + - * / // % ** 与常用函数"
    )


def _eval(node: ast.AST) -> float | int:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CONSTS:
            return _CONSTS[node.id]
        raise ValueError(f"未知符号：{node.id}")
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval(node.left)
        right = _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 10000:
            raise ValueError("指数过大")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS:
            raise ValueError("不支持的函数")
        if node.keywords:
            raise ValueError("不支持关键字参数")
        return _FUNCS[node.func.id](*[_eval(a) for a in node.args])
    if isinstance(node, (ast.Tuple, ast.List)):
        return [_eval(e) for e in node.elts]  # type: ignore[return-value]
    raise ValueError(f"不支持的语法：{type(node).__name__}")


def _fmt(value) -> str:
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isfinite(value) and value == int(value) and abs(value) < 1e16:
            return str(int(value))
        return f"{value:.10g}"
    if isinstance(value, list):
        return "[" + ", ".join(_fmt(v) for v in value) + "]"
    return str(value)


async def run(args: CalculatorArgs) -> str:
    expr = args.expression.strip().replace("×", "*").replace("÷", "/").replace("^", "**")
    if not expr:
        return fail("计算失败：表达式为空", code="invalid_expression")
    if len(expr) > 200:
        return fail("计算失败：表达式过长（上限 200 字符）", code="too_long", data={"length": len(expr), "limit": 200})
    try:
        tree = ast.parse(expr, mode="eval")
        result = _eval(tree)
    except ZeroDivisionError:
        return fail("计算失败：除数不能为 0", code="divide_by_zero", data={"expression": expr})
    except Exception as exc:  # noqa: BLE001
        return fail(f"计算失败：{exc}", code="invalid_expression", data={"expression": expr})
    value = _fmt(result)
    return ok(f"{expr} = {value}", {"expression": expr, "result": value})


register(
    ToolSpec(
        name="calculator",
        display_name="计算器",
        description=(
            "精确计算数学表达式，不要心算。支持 + - * / // % **、括号，"
            "以及 sqrt/sin/cos/tan/log/log10/exp/fabs/factorial/gcd/round/abs/min/max 和常量 pi/e。"
            "返回 表达式 = 结果（同时在 data.result 里给出结果）。"
        ),
        category="compute",
        args_model=CalculatorArgs,
        handler=run,
    )
)
