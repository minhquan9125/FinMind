"""Web chat persistence in Supabase Postgres. No file writes or JSON fallback."""
import asyncio
import logging
import math
import time
import uuid

from .chat_types import ChatError, validate_uuid
from .chat_logic import append_turn, new_document, snapshot, validate_input
from .chat_repository import ChatRepository

logger = logging.getLogger(__name__)


class PostgresSessionStore:
    def __init__(self, pool=None, *, engine=None, repository=None, max_sessions: int = 200):
        self.engine = engine
        self.repository = repository if repository is not None else ChatRepository(pool)
        self.max_sessions = max_sessions

    @staticmethod
    def _identity(owner, sid=None):
        return validate_uuid(owner, 'Owner ID'), validate_uuid(sid, 'Session ID') if sid is not None else None

    async def _enforce_session_cap(self, owner: str) -> None:
        if self.max_sessions and hasattr(self.repository, 'list'):
            existing = await self.repository.list(owner)
            if len(existing) >= self.max_sessions:
                raise ChatError(
                    429,
                    f'Bạn đã đạt giới hạn tối đa {self.max_sessions} phiên trò chuyện. Hãy xóa bớt phiên cũ trước khi tạo thêm.',
                )

    async def create(self, owner):
        owner, _ = self._identity(owner)
        await self._enforce_session_cap(owner)
        doc = new_document(owner, str(uuid.uuid4()))
        doc['metadata']['execution_mode'] = 'LIVE' if self.engine is not None else 'FIXTURE'
        await self.repository.create(owner, doc)
        return await snapshot(doc)

    async def list(self, owner):
        owner, _ = self._identity(owner)
        return await self.repository.list(owner)

    async def get(self, owner, session_id):
        owner, sid = self._identity(owner, session_id)
        return await snapshot(await self.repository.get(owner, sid))

    async def export_doc(self, owner, session_id):
        """The owner's full session document, for chat_export (same ownership check as get)."""
        owner, sid = self._identity(owner, session_id)
        return await self.repository.get(owner, sid)

    async def send(self, owner, session_id, text, revision):
        owner, sid = self._identity(owner, session_id)
        text = validate_input(text, revision)
        timeout = self.engine.retrieval_timeout+self.engine.limits.read_timeout_seconds+5 if self.engine is not None else 10
        seconds = max(60, math.ceil(timeout)+30)
        t0 = time.perf_counter()
        doc, lease = await self.repository.claim(owner, sid, revision, seconds)
        t_claim = time.perf_counter()
        committed = False
        from ..documents.research_metrics import request_owner
        identity = request_owner.set((owner, sid))
        try:
            updated = await append_turn(doc, text, self.engine)
            t_turn = time.perf_counter()
            await self.repository.commit(owner, sid, lease, revision, updated)
            t_commit = time.perf_counter()
            committed = True
            logging.getLogger('uvicorn.error').info(
                'chat_turn_timing claim_ms=%d turn_ms=%d commit_ms=%d total_ms=%d',
                round((t_claim - t0) * 1000),
                round((t_turn - t_claim) * 1000),
                round((t_commit - t_turn) * 1000),
                round((t_commit - t0) * 1000),
            )
            return await snapshot(updated)
        finally:
            request_owner.reset(identity)
            if not committed:
                try:
                    await asyncio.shield(self.repository.release(owner, sid, lease))
                except Exception:
                    # The finite DB lease also recovers process/network failure.
                    # No raw exceptions/DSNs or fallback to local files.
                    logger.warning('Chat lease cleanup unavailable; bounded lease will expire')

    async def resume(self, owner, session_id):
        owner, sid = self._identity(owner, session_id)
        await self._enforce_session_cap(owner)
        source = await self.repository.get(owner, sid)
        doc = new_document(owner, str(uuid.uuid4()), source)
        await self.repository.create(owner, doc)
        return await snapshot(doc)

    async def delete(self, owner, session_id):
        owner, sid = self._identity(owner, session_id)
        await self.repository.delete(owner, sid)
