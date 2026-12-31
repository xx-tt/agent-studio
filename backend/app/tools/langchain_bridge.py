from __future__ import annotations

import inspect
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, ValidationError

from app.tools.base import ToolSpec, full_description, get_spec
from app.tools.result import fail


def _make_runner(spec: ToolSpec):
    async def _run(**kwargs: Any) -> str:
        try:
            args: BaseModel = spec.args_model(**kwargs)
        except ValidationError as exc:
            # 参数不合法也要返回统一信封，让模型看 code 自己修正参数
            return fail(
                f"参数不合法：{exc.errors(include_url=False)}",
                code="invalid_args",
                data={"tool": spec.name},
            )
        return await spec.handler(args)

    _run.__name__ = spec.name
    _run.__doc__ = spec.description
    # StructuredTool 需要能从签名推断参数；这里只保留 **kwargs，真正的校验交给 args_schema
    _run.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
        [inspect.Parameter("kwargs", inspect.Parameter.VAR_KEYWORD)]
    )
    return _run


def build_lc_tools(names: list[str]) -> list[StructuredTool]:
    tools: list[StructuredTool] = []
    for name in names:
        spec = get_spec(name)
        if spec is None:
            continue
        tools.append(
            StructuredTool.from_function(
                coroutine=_make_runner(spec),
                name=spec.name,
                description=full_description(spec),
                args_schema=spec.args_model,
            )
        )
    return tools
