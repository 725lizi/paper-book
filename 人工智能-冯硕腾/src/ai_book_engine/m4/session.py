from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ..retrieval import ConversationMemory


@dataclass
class SessionState:
    session_id: str
    memory: ConversationMemory = field(default_factory=ConversationMemory)
    turns: list[dict[str, Any]] = field(default_factory=list)


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._lock = threading.RLock()

    def get_or_create(self, session_id: str) -> SessionState:
        with self._lock:
            if session_id not in self._sessions:
                self._sessions[session_id] = SessionState(session_id=session_id)
            return self._sessions[session_id]

    def append(
        self,
        session_id: str,
        modality: str,
        user_content: Any,
        assistant_content: Any,
    ) -> dict[str, Any]:
        state = self.get_or_create(session_id)
        turn = {
            'turn_id': len(state.turns) + 1,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'session_id': session_id,
            'modality': modality,
            'user': user_content,
            'assistant': assistant_content,
        }
        with self._lock:
            state.turns.append(turn)
        return turn

    def history(self, session_id: str) -> list[dict[str, Any]]:
        state = self.get_or_create(session_id)
        with self._lock:
            return list(state.turns)

    def memory(self, session_id: str) -> ConversationMemory:
        return self.get_or_create(session_id).memory

