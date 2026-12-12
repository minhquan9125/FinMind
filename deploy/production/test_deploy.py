import importlib.util
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location('finmind_deploy', Path(__file__).with_name('deploy.py'))
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)

COMPOSE = '''services:
  backend:
    image: finmind-backend:before
    volumes: [./state:/state]
  frontend:
    image: finmind-frontend:before
    volumes: [/etc/letsencrypt:/etc/letsencrypt:ro]
'''


def test_changes_images_and_retains_private_state_and_tls_mounts():
    result = deploy.replace_images(COMPOSE, 'finmind-backend:auto-123', 'finmind-frontend:auto-123')
    assert result == COMPOSE.replace('finmind-backend:before', 'finmind-backend:auto-123').replace(
        'finmind-frontend:before', 'finmind-frontend:auto-123')


@pytest.mark.parametrize('compose', [COMPOSE.replace('finmind-backend:before','other:backend'),
                                     COMPOSE + '    image: finmind-backend:duplicate\n'])
def test_ambiguous_compose_fails_before_switching(compose):
    with pytest.raises(ValueError):
        deploy.replace_images(compose, 'finmind-backend:auto-123', 'finmind-frontend:auto-123')


def test_failed_warmup_restores_images_scheduler_and_release_marker(tmp_path, monkeypatch):
    home = tmp_path/'auto';app = tmp_path/'app';home.mkdir();app.mkdir()
    d = deploy.Deployer({'home':str(home),'app':str(app),'branch':'cleanup/model-b-20261127'})
    d.compose.write_text(COMPOSE)
    previous = {'revision':'before','backend':'finmind-backend:before','frontend':'finmind-frontend:before'}
    d.state.write_text(json.dumps(previous))
    commands = []
    monkeypatch.setattr(deploy.time, 'time_ns', lambda: 1)
    monkeypatch.setattr(deploy, 'run', lambda args, **kw: commands.append(args))
    monkeypatch.setattr(deploy, 'output', lambda args: 'finmind-news-scheduler\nfinmind-auto-scheduler-aaaaaaaaaaaa-1')
    d.web_up = Mock(side_effect=[RuntimeError('new warmup failed'), None])
    with pytest.raises(RuntimeError, match='new warmup failed'):
        d.promote('a'*40,'finmind-backend:auto-a','finmind-frontend:auto-a',tmp_path)
    assert d.compose.read_text() == COMPOSE
    assert json.loads(d.state.read_text()) == previous
    assert not d.pending.exists()
    assert ['docker','rename','finmind-auto-scheduler-aaaaaaaaaaaa-1','finmind-news-scheduler'] in commands
    assert d.web_up.call_count == 2


def test_pending_deployment_recovers_prior_release_marker(tmp_path, monkeypatch):
    home=tmp_path/'auto';app=tmp_path/'app';home.mkdir();app.mkdir()
    d=deploy.Deployer({'home':str(home),'app':str(app)})
    backup=tmp_path/'before.yml';backup.write_text(COMPOSE)
    d.compose.write_text('broken');d.state.write_text('{"revision":"unfinished"}')
    monkeypatch.setattr(deploy,'output',lambda args:'finmind-news-scheduler')
    monkeypatch.setattr(deploy,'run',lambda *args,**kwargs:None)
    d.web_up=Mock()
    d.rollback({'scheduler_backup':'missing-backup','compose_backup':str(backup),'previous_state':None})
    assert d.compose.read_text()==COMPOSE
    assert not d.state.exists()


def test_artifact_retention_cannot_remove_persistent_data_or_foreign_images(tmp_path, monkeypatch):
    home=tmp_path/'auto';app=tmp_path/'app';home.mkdir();app.mkdir()
    d=deploy.Deployer({'home':str(home),'app':str(app),'runtime_base':'finmind-backend:pinned'})
    old,current,previous='a'*40,'b'*40,'c'*40
    for sha in (old,current,previous):
        (home/'releases'/sha/'context').mkdir(parents=True)
    persistent=app/'state';persistent.mkdir();(persistent/'keep').write_text('data')
    d.state.write_text(json.dumps({'revision':current,'backend':'finmind-backend:auto-'+current[:12],
        'frontend':'finmind-frontend:auto-'+current[:12], 'previous':{'revision':previous,
        'backend':'finmind-backend:auto-'+previous[:12],'frontend':'finmind-frontend:auto-'+previous[:12]}}))
    def output(args):
        if args[1]=='ps':return ''
        return 'postgres:17\nfinmind-backend:auto-aaaaaaaaaaaa\nfinmind-backend:auto-bbbbbbbbbbbb'
    monkeypatch.setattr(deploy,'output',output)
    calls=[]
    monkeypatch.setattr(deploy.subprocess,'run',lambda args,**kw:calls.append(args))
    d.cleanup()
    assert not (home/'releases'/old/'context').exists()
    assert (home/'releases'/current/'context').exists()
    assert (home/'releases'/previous/'context').exists()
    assert (persistent/'keep').read_text()=='data'
    assert calls==[
        ['docker','image','rm','finmind-backend:auto-aaaaaaaaaaaa'],
        ['docker','builder','prune','-f','--keep-storage','2GB'],
        ['docker','image','prune','-f'],
    ]
