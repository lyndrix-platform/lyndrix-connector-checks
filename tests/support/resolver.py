"""A resolver for tests: names map to addresses the test chooses, and the answer can change between two lookups."""

from __future__ import annotations

import socket


class FakeResolver:
    def __init__(self, mapping: dict[str, list[str]] | None = None) -> None:
        self.mapping: dict[str, list[str]] = dict(mapping or {})
        self.lookups: list[str] = []

    async def __call__(self, host: str, port: int) -> list[str]:
        self.lookups.append(host)
        if host not in self.mapping:
            raise socket.gaierror(socket.EAI_NONAME, "unknown name")
        return list(self.mapping[host])
