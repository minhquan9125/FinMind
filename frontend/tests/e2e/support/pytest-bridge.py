"""Run selected pytest nodes without loading local service configuration."""
from contextvars import ContextVar
import json
import os
from pathlib import Path
import platform
import socket
import sys

# Pre-populate platform.uname() cache on Windows before adding the audit hook
# so importing packages such as asyncpg does not spawn subprocesses under hook.
platform.uname()

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

import dotenv
import pytest

# Some adapters read dotenv directly, independently of the application Settings.
dotenv.dotenv_values = lambda *args, **kwargs: {}
dotenv.load_dotenv = lambda *args, **kwargs: False

from src.core.config import Settings

Settings.model_config["env_file"] = None

# asyncio uses a private socketpair for its wakeup signal on Windows.
creating_socket_pair = ContextVar("creating_socket_pair", default=False)
stdlib_socketpair = socket.socketpair


def private_socketpair(*args, **kwargs):
    token = creating_socket_pair.set(True)
    try:
        return stdlib_socketpair(*args, **kwargs)
    finally:
        creating_socket_pair.reset(token)


socket.socketpair = private_socketpair


def deny_network(event, args):
    if event == "socket.connect" and creating_socket_pair.get():
        return
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                 "socket.sendto", "subprocess.Popen", "os.system"}:
        raise RuntimeError("QA sandbox: external IO is disabled for offline pytest")


sys.addaudithook(deny_network)


class NodeResults:
    def __init__(self, selectors):
        self.selectors = selectors
        self.nodes = {}
        self.collection_errors = {}

    def pytest_collection_modifyitems(self, config, items):
        selected, deselected = [], []
        for item in items:
            matched = any(item.nodeid == selector or item.nodeid.startswith((selector + "[", selector + "::"))
                          for selector in self.selectors)
            (selected if matched else deselected).append(item)
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors[report.nodeid] = report.longreprtext[-1700:]

    def pytest_runtest_logreport(self, report):
        record = self.nodes.setdefault(report.nodeid, {"status": "passed"})
        if report.failed:
            message = report.longreprtext
            record.update(status="blocked" if "QA sandbox:" in message else "failed",
                          detail=message[-3600:])
        elif report.skipped and record["status"] == "passed":
            record.update(status="skipped", detail=str(report.longrepr)[-500:])
        elif report.when == "call":
            record["tested"] = True


directory = Path(sys.argv[1]).resolve()
selectors = json.loads((directory / "selectors.json").read_text(encoding="utf-8"))
os.chdir(ROOT / "backend")
results = NodeResults(selectors)
files = list(dict.fromkeys(selector.split("::")[0] for selector in selectors))
exit_code = pytest.main([
    "-q", "--tb=short", "--continue-on-collection-errors", "-p", "no:cacheprovider",
    "-p", "pytest_asyncio.plugin", "--basetemp", str(directory / "pytest-tmp"), *files,
], plugins=[results])
(directory / "outcomes.json").write_text(
    json.dumps({"exitCode": int(exit_code), "nodes": results.nodes,
                "collectionErrors": results.collection_errors}, ensure_ascii=False), encoding="utf-8",
)
