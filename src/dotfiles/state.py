"""States produced while inspecting a dotfile destination."""

from __future__ import annotations

from enum import Enum


class DotfileState(str, Enum):
    """The relationship between a configured source and its destination."""

    CONFIGURED = "configurado"
    MISSING = "inexistente"
    BROKEN_LINK = "link quebrado"
    LOCAL_FILE = "arquivo local"
    OTHER_LINK = "link para outro local"
    BLOCKED = "bloqueado"

    @property
    def expected_action(self) -> str:
        """Return the next action a future installer would be expected to take."""

        return {
            DotfileState.CONFIGURED: "nenhuma",
            DotfileState.MISSING: "criar link",
            DotfileState.BROKEN_LINK: "reparar link quebrado",
            DotfileState.LOCAL_FILE: "guardar backup e criar link",
            DotfileState.OTHER_LINK: "substituir link após confirmação",
            DotfileState.BLOCKED: "resolver bloqueio manualmente",
        }[self]
