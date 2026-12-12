"""Host branch poller. No credentials in Git; no database migrations or data deletion."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
import urllib.request


def run(args, **kwargs):
    return subprocess.run(args, check=True, text=True, timeout=1800, **kwargs)


def output(args):
    return run(args, capture_output=True).stdout.strip()


def atomic(path, data):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(data)
    temporary.chmod(0o600)
    os.replace(temporary, path)


def replace_images(compose, backend, frontend):
    # This deployment owns exactly the existing backend/frontend image fields.
    if not all(re.fullmatch(r'finmind-(backend|frontend):[a-zA-Z0-9_.-]+', x) for x in (backend, frontend)):
        raise ValueError('Unexpected image name')
    for family, image in [('backend', backend), ('frontend', frontend)]:
        compose, count = re.subn(r'(?m)^(\s*image:\s*)finmind-' + family + r':[^\s]+\s*$',
                                lambda m: m[1] + image, compose)
        if count != 1:
            raise ValueError('Expected exactly one ' + family + ' service image')
    return compose


def wait_ready(timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen('http://127.0.0.1:18000/api/health', timeout=5) as response:
                data = json.load(response)
            if (data.get('status') == 'ok' and data.get('research_warmup', {}).get('status') == 'ready'
                    and data.get('router_warmup', {}).get('status') == 'ready'):
                return
        except (OSError, ValueError):
            pass
        time.sleep(3)
    raise RuntimeError('Backend warmup did not become ready')


class Deployer:
    def __init__(self, config):
        self.config = config
        self.home = Path(config['home']).resolve()
        self.app = Path(config['app']).resolve()
        self.compose = self.app / 'compose.yml'
        self.state = self.home / 'state.json'
        self.pending = self.home / 'pending.json'

    def web_up(self):
        run(['docker', 'compose', '-f', str(self.compose), 'up', '-d', '--no-deps',
             '--wait', '--wait-timeout', '240', 'backend', 'frontend'])
        wait_ready()

    def scheduler_up(self, image):
        root = Path(self.config['scheduler'])
        run(['docker', 'run', '-d', '--name', 'finmind-news-scheduler', '--restart', 'unless-stopped',
             '--network', 'host', '--memory', '3584m', '--memory-swap', '3584m', '--cpus', '1.5',
             '--env-file', str(root / 'private/scheduler.env'), '-e', 'PYTHONPATH=/app:/app/backend',
             '-v', str(root / 'state') + ':/state', '-v', str(root / 'models') + ':/models',
             '--log-opt', 'max-size=10m', '--log-opt', 'max-file=3',
             '--health-start-period', '120s', '--health-interval', '60s',
             '--health-cmd', 'python -c "import os,time; assert time.time()-os.stat(\'/state/heartbeat\').st_mtime<10800"',
             image, 'python', '/app/backend/daemon.py'])
        code = ('from src.core.config import get_settings; from src.documents.admin_ingestion import Queue;'
                'q=Queue(get_settings().admin_ingestion_directory); assert q.postgres; q.config(); print("QUEUE_READY")')
        run(['docker', 'exec', 'finmind-news-scheduler', 'python', '-c', code])
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if output(['docker', 'inspect', '--format', '{{.State.Running}}', 'finmind-news-scheduler']) != 'true':
                raise RuntimeError('Scheduler exited')
            # A heartbeat produced after this container's start proves the daemon reached its loop.
            code = ('import os,time; assert time.time()-os.stat("/state/heartbeat").st_mtime<10')
            if subprocess.run(['docker', 'exec', 'finmind-news-scheduler', 'python', '-c', code],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                return
            time.sleep(2)
        raise RuntimeError('Scheduler did not produce a heartbeat')

    def rollback(self, pending):
        backup = pending['scheduler_backup']
        names = output(['docker', 'ps', '-a', '--format', '{{.Names}}']).splitlines()
        if backup in names:
            if 'finmind-news-scheduler' in names:
                run(['docker', 'rm', '-f', 'finmind-news-scheduler'])
            run(['docker', 'rename', backup, 'finmind-news-scheduler'])
            run(['docker', 'start', 'finmind-news-scheduler'])
        else:
            # A previous process may have stopped the original just before renaming it.
            run(['docker', 'start', 'finmind-news-scheduler'])
        atomic(self.compose, Path(pending['compose_backup']).read_text())
        self.web_up()
        if pending.get('previous_state') is not None:
            atomic(self.state, json.dumps(pending['previous_state']))
        else:
            self.state.unlink(missing_ok=True)
        self.pending.unlink(missing_ok=True)

    def busy(self):
        running = output(['docker', 'ps', '--format', '{{.Names}}']).splitlines()
        if any(n in running for n in ['finmind-price-refresh', 'finmind-financial-refresh']):
            return True
        code = ('from src.core.config import get_settings; from src.documents.admin_ingestion import Queue;'
                'q=Queue(get_settings().admin_ingestion_directory);'
                'print(int(any(j["status"] in ("QUEUED","RUNNING") for j in q.jobs())))')
        return output(['docker', 'exec', 'finmind-production-backend-1', 'python', '-c', code]) != '0'

    def promote(self, revision, backend, frontend, release):
        before = self.compose.read_text()
        after = replace_images(before, backend, frontend)
        backup = release / 'compose.before.yml'
        atomic(backup, before)
        scheduler_backup = 'finmind-auto-scheduler-' + revision[:12] + '-' + str(time.time_ns())
        previous_state = json.loads(self.state.read_text()) if self.state.exists() else None
        pending = dict(revision=revision, scheduler_backup=scheduler_backup, compose_backup=str(backup),
                       previous_state=previous_state)
        atomic(self.pending, json.dumps(pending))
        try:
            run(['docker', 'stop', '-t', '60', 'finmind-news-scheduler'])
            run(['docker', 'rename', 'finmind-news-scheduler', scheduler_backup])
            atomic(self.compose, after)
            self.web_up()
            # Verify the actual HTTPS bundle, not just a healthy nginx process.
            with urllib.request.urlopen('https://finmind.tech/deployment.txt', timeout=20) as response:
                if response.read().decode().strip() != revision:
                    raise RuntimeError('HTTPS frontend revision does not match')
            self.scheduler_up(backend)
            atomic(self.state, json.dumps(dict(revision=revision, backend=backend, frontend=frontend,
                                               deployed_at=time.time(), branch=self.config['branch'],
                                               previous={k:previous_state.get(k) for k in ('revision','backend','frontend')}
                                               if previous_state else None)))
            self.pending.unlink()
        except BaseException:
            self.rollback(pending)
            raise

    def build(self, revision, release):
        backend = 'finmind-backend:auto-' + revision[:12]
        frontend = 'finmind-frontend:auto-' + revision[:12]
        context = release / 'context'
        if not context.exists():
            context.mkdir()
            archive = release / 'source.tar'
            paths = ['backend/src', 'backend/scripts', 'backend/resources', 'backend/tests',
                     'backend/requirements.txt', 'backend/requirements.docker.constraints.txt',
                     'backend/market-live-js', 'frontend', 'data_pipeline', 'deploy/production']
            with archive.open('wb') as stream:
                run(['git', '-C', str(self.home / 'source.git'), 'archive', '--format=tar', revision, *paths], stdout=stream)
            with tarfile.open(archive) as source:
                source.extractall(context, filter='data')
            archive.unlink()
        for family, image in [('backend', backend), ('frontend', frontend)]:
            command = ['docker', 'build', '--network', 'host', '--build-arg', 'REVISION=' + revision,
                       '-f', str(context / 'deploy/production' / (family + '.Dockerfile')), '-t', image]
            if family == 'frontend':
                command += ['--build-arg', 'VITE_GOOGLE_CLIENT_ID=' + self.config['google_client_id']]
            else:
                command += ['--build-arg', 'RUNTIME_BASE=' + self.config['runtime_base']]
            run(command + [str(context)])
        tests = ['test_market_data_js_feed', 'test_market_data_sdk', 'test_market_data_validation',
                 'test_market_data_live', 'test_market_data_live_wait', 'test_market_dual_cadence',
                 'test_market_data_auth_lifespan', 'test_market_data_live_api', 'test_market_session_status',
                 'test_market_dual_runtime', 'test_verified_hybrid_graph', 'test_shared_source_integrity',
                 'test_compacted_annual_identity', 'test_market_chat_js_prices', 'test_market_research']
        run(['docker', 'run', '--rm', '--network', 'none', '--memory', '1200m', '--cpus', '1',
             '-e', 'FINMIND_LIVE_ENABLED=0', backend, 'python', '-m', 'pytest',
             *['/app/backend/tests/' + test + '.py' for test in tests], '-q'])
        return backend, frontend

    def execute(self, force=False):
        if self.pending.exists():
            self.rollback(json.loads(self.pending.read_text()))
        mirror = self.home / 'source.git'
        if not mirror.exists():
            run(['git', 'init', '--bare', str(mirror)])
            run(['git', '-C', str(mirror), 'remote', 'add', 'origin', self.config['repo']])
        run(['git', '-C', str(mirror), 'fetch', '--depth=1', 'origin', self.config['branch']])
        revision = output(['git', '-C', str(mirror), 'rev-parse', 'FETCH_HEAD'])
        if not re.fullmatch('[0-9a-f]{40}', revision):
            raise ValueError('Invalid Git revision')
        current = json.loads(self.state.read_text()) if self.state.exists() else {}
        if current.get('revision') == revision and not force:
            print('UP_TO_DATE ' + revision, flush=True)
            return
        error_file = self.home / 'last-error.json'
        if error_file.exists() and not force:
            error = json.loads(error_file.read_text())
            if error.get('revision') == revision and time.time() - error['at'] < 900:
                print('FAILED_REVISION_COOLDOWN ' + revision, flush=True)
                return
        self.attempt_revision = revision
        if self.busy():
            print('DEFERRED_ACTIVE_DATA_JOB', flush=True)
            return
        if shutil.disk_usage(self.home).free < 2 * 1024**3:
            try:
                self.cleanup()
            except Exception:
                pass
        if shutil.disk_usage(self.home).free < 2 * 1024**3:
            raise RuntimeError('Less than 2 GiB free; deployment deferred')
        release = self.home / 'releases' / revision
        release.mkdir(parents=True, exist_ok=True)
        backend, frontend = self.build(revision, release)
        if self.busy():
            print('DEFERRED_ACTIVE_DATA_JOB_AFTER_BUILD', flush=True)
            return
        self.promote(revision, backend, frontend, release)
        error_file.unlink(missing_ok=True)
        try:
            self.cleanup()
        except Exception as exc:
            # Cleanup cannot turn an otherwise successful promotion into a failure.
            print('ARTIFACT_CLEANUP_DEFERRED ' + type(exc).__name__, flush=True)
        print('DEPLOYED ' + revision, flush=True)

    def cleanup(self):
        """Retain the current and previous automatic build artifacts; never touch data volumes."""
        state = json.loads(self.state.read_text())
        previous = state.get('previous') or {}
        keep_revisions = {state.get('revision'), previous.get('revision')}
        keep_images = {state.get('backend'), state.get('frontend'), previous.get('backend'),
                       previous.get('frontend'), self.config['runtime_base']}
        release_root = (self.home / 'releases').resolve()
        for release in release_root.iterdir():
            if re.fullmatch('[0-9a-f]{40}', release.name) and release.name not in keep_revisions:
                context = release / 'context'
                if context.is_dir() and not context.is_symlink() and context.resolve().is_relative_to(release_root):
                    shutil.rmtree(context)
        names = output(['docker','ps','-a','--filter','status=exited','--format','{{.Names}}']).splitlines()
        backups = sorted(n for n in names if re.fullmatch(r'finmind-auto-scheduler-[0-9a-f]{12}(?:-[0-9]+)?',n))
        newest = max(backups, key=lambda n:int(n.rsplit('-',1)[-1]) if n.rsplit('-',1)[-1].isdigit() else 0, default=None)
        for name in backups:
            if name != newest:
                subprocess.run(['docker','rm',name], stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        images = output(['docker','images','--filter','label=finmind.managed-by=branch-deployer',
                         '--format','{{.Repository}}:{{.Tag}}']).splitlines()
        for image in images:
            if image not in keep_images and re.fullmatch(r'finmind-(backend|frontend):auto-[0-9a-f]{12}',image):
                subprocess.run(['docker','image','rm',image], stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['docker','builder','prune','-f','--keep-storage','2GB'],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        subprocess.run(['docker','image','prune','-f'],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def main():
    import fcntl
    parser = argparse.ArgumentParser()
    parser.add_argument('--config', required=True)
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    config = json.loads(Path(args.config).read_text())
    home = Path(config['home'])
    home.mkdir(parents=True, exist_ok=True)
    os.environ['GIT_TERMINAL_PROMPT'] = '0'
    with (home / 'deploy.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('DEPLOYMENT_ALREADY_RUNNING')
            return
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        deployer = Deployer(config)
        try:
            deployer.execute(args.force)
        except Exception as exc:
            atomic(home / 'last-error.json', json.dumps({'at':time.time(), 'type':type(exc).__name__,
                   'message':str(exc), 'revision':getattr(deployer,'attempt_revision',None)}))
            raise


if __name__ == '__main__':
    main()
