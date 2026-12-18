"""声明式路由表：URL 与处理动作的对应关系集中可见。

路由按注册顺序匹配，先具体后通配。动作是 Handler 上的方法名，
统一签名 ``action(match, query)``，由 Handler._dispatch 负责调用与异常映射。
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    method: str
    pattern: re.Pattern
    action: str
    name: str


class Router:
    def __init__(self) -> None:
        self._routes: list[Route] = []

    def add(self, method: str, pattern: str, action: str,
            name: str = "") -> "Router":
        self._routes.append(
            Route(method.upper(), re.compile(pattern), action, name or pattern))
        return self

    def match(self, method: str, path: str) -> tuple[Route | None, re.Match | None]:
        for route in self._routes:
            if route.method != method:
                continue
            m = route.pattern.fullmatch(path)
            if m is not None:
                return route, m
        return None, None

    def actions(self) -> list[tuple[str, str, str]]:
        """给自检脚本用：列出所有已注册路由。"""
        return [(r.method, r.pattern.pattern, r.action) for r in self._routes]
