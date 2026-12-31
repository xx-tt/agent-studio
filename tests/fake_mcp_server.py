"""测试用假 MCP server：提供 echo / now 两个工具，走 stdio 传输。

用法：python tests/fake_mcp_server.py
"""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("demo")


@mcp.tool()
def echo(text: str = "hi") -> str:
    """把输入文本原样返回，用于验证 MCP 调用通路。"""
    return f"echo: {text}"


@mcp.tool()
def add(a: int = 0, b: int = 0) -> str:
    """计算 a+b 的和并以字符串返回。"""
    return str(a + b)


if __name__ == "__main__":
    mcp.run()
