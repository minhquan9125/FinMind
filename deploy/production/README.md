# Production branch deployment

Production URL: https://finmind.tech
Watched branch: `cleanup/model-b-20261127` in `minhquan9125/FinMind`.

After a push or merge to this branch, the VPS timer checks it within roughly one
minute of the previous check completing. A new commit builds backend and frontend
images tagged with its commit ID, runs backend regression tests and frontend unit
tests/build, then promotes both images and the news scheduler. Builds can take
several minutes; no local computer, GitHub secret or interactive login is needed.
The repository must remain readable by the VPS; a private repository requires a
read-only GitHub deploy key configured on the host.

The existing production runtime supplies model artifacts and OS packages. Python
requirements and the Vnstock JS lockfile are installed from the new commit. The
runtime base is pinned in private host configuration. Runtime OS/base changes
require updating that configuration deliberately.

Deployment waits while admin ingestion or price/report jobs are active. A failed
build leaves production running. Failed backend warmup, frontend revision check
or scheduler readiness restores the prior images and scheduler. A failed commit
has a 15-minute retry cooldown; a different commit is attempted immediately on
the next check. A pending promotion is rolled back when the controller restarts.
Automatic build artifacts retain the current and previous releases; older build
contexts, stopped automatic worker backups and unused automatic image tags are
removed after success. Persistent data volumes are never part of cleanup.

Private environment files, PostgreSQL, Neo4j, corpora, sources, uploads, TLS
certificates and persistent state stay on the VPS. This process never runs SQL
migrations or resets data. Schema changes need a compatible migration before the
code relying on them is promoted.

The first installation copies the reviewed controller and systemd units onto the
host. Future edits to `deploy.py` or the units need a host controller update;
application code and Dockerfiles are read from each watched commit automatically.

Host operations:

```sh
systemctl list-timers finmind-auto-deploy.timer
journalctl -u finmind-auto-deploy.service -n 100 --no-pager
cat /home/nhan/finmind-autodeploy/state.json
systemctl start finmind-auto-deploy.service
systemctl stop finmind-auto-deploy.timer
```

`/deployment.txt` returns the deployed frontend commit ID. The backend image has
the same revision in `/app/REVISION`. Host cron jobs use the running backend image
after installation, so daily data refresh code follows the deployed release.
No webhook receiver or public deployment port is opened.
