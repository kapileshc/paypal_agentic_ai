"""Trusted metadata and permission-filtered lexical tool discovery."""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    required_scopes: frozenset[str]
    mutates: bool = False

    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z0-9_.]*", self.name):
            raise ValueError("Tool names must be stable lowercase identifiers")
        if not self.description.strip():
            raise ValueError("Tool description is required")
        if not isinstance(self.required_scopes, frozenset):
            raise TypeError("required_scopes must be a frozenset")
        if not self.required_scopes:
            raise ValueError("Each tool must declare an authorization scope")


def terms(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


class Registry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self._tools[tool.name] = tool

    def search(self, query: str, scopes: frozenset[str], limit: int = 5) -> list[Tool]:
        if not 1 <= limit <= 20:
            raise ValueError("limit must be between 1 and 20")
        query_terms = terms(query)
        scored = []
        for tool in self._tools.values():
            if not tool.required_scopes.issubset(scopes):
                continue
            score = len(query_terms & terms(tool.name.replace("_", " ") + " " + tool.description))
            if score:
                scored.append((score, tool))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        return [tool for _, tool in scored[:limit]]

    def ranked_search(self, query: str, scopes: frozenset[str], limit: int = 5) -> list[Tool]:
        from paypal_agent.discovery.retrieval import rank
        eligible = (tool for tool in self._tools.values() if tool.required_scopes <= scopes)
        return rank(query, eligible, limit)
