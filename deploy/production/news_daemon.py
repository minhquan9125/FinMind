"""Shared admin queue worker; deployment checks queue idleness before replacing it."""
import asyncio
import json
import signal
import threading
from pathlib import Path

from src.core.config import get_settings
from src.documents.admin_ingestion import Queue
from src.documents.admin_news_index import connect_writer
from src.documents.admin_pipeline import run_full
from src.documents.job_recovery import recover_stopped_jobs
from src.documents.shared_serving import shared_pointer

settings = get_settings()
queue = Queue(settings.admin_ingestion_directory)
stop = threading.Event()
signal.signal(signal.SIGTERM, lambda *_: stop.set())
signal.signal(signal.SIGINT, lambda *_: stop.set())


async def refresh():
    connection = await connect_writer(settings)
    try:
        await shared_pointer().refresh(connection)
    finally:
        await connection.close()


while not stop.is_set():
    try:
        asyncio.run(refresh())
        recover_stopped_jobs(queue)
        ident = queue.due()
        if ident:
            print(json.dumps({'event': 'pipeline_started', 'job_id': ident}), flush=True)
            summary = run_full(queue, ident, settings)
            print(json.dumps({'event': 'pipeline_finished', 'summary': summary}), flush=True)
        Path('/state/heartbeat').touch()
    except Exception as exc:
        print(json.dumps({'event': 'scheduler_error', 'code': type(exc).__name__}), flush=True)
    stop.wait(30)
