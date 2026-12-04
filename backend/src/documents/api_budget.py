"""Admin-set local cost estimates and HARD_STOP spending gate for paid API budgets."""
from datetime import datetime,timezone
from decimal import Decimal
import json
import threading
import time
import uuid
from .research_metrics import ResearchMetrics,VN,utc_now

DEFAULT={'mode':'unconfigured','period':'month','limit_usd':'10','warn_at':80,'rates':[]}

_BUDGET_LOCK = threading.Lock()
_BUDGET_EPOCH = 0


def _is_paid_only_model(model: str) -> bool:
    """Models with no free tier (e.g. OpenAI fallback) must always be priced and capped."""
    return str(model or '').lower().startswith(('gpt-', 'o1', 'o3', 'o4', 'chatgpt-'))


def budget_changed() -> None:
    """Notify cached budget gates that configuration or spend changed."""
    global _BUDGET_EPOCH
    with _BUDGET_LOCK:
        _BUDGET_EPOCH += 1


class ApiBudget:
    def __init__(self,root):
        self.metrics=ResearchMetrics(root)
        if self.metrics.postgres: return
        with self.metrics.connect() as conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS budget_versions(
                id TEXT PRIMARY KEY,created_at TEXT NOT NULL,actor TEXT NOT NULL,reason TEXT NOT NULL,config TEXT NOT NULL)''')

    def configuration(self):
        with self.metrics.connect() as conn:
            rows=conn.execute('SELECT * FROM budget_versions ORDER BY rowid DESC LIMIT 50').fetchall()
        history=[{**{k:v for k,v in dict(r).items() if k!='_ordinal'},'config':json.loads(r['config'])} for r in rows]
        return {'config':history[0]['config'] if history else DEFAULT,'version':history[0]['id'] if history else None,'history':history}

    def save(self,config,actor,reason,expected_version):
        with self.metrics.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            current=conn.execute('SELECT id FROM budget_versions ORDER BY rowid DESC LIMIT 1').fetchone()
            if (current[0] if current else None)!=expected_version:raise ValueError('BUDGET_CONFIG_CHANGED')
            ident=str(uuid.uuid4())
            conn.execute('INSERT INTO budget_versions VALUES(?,?,?,?,?)',(ident,utc_now(),actor,reason,json.dumps(config)))
        budget_changed()
        return ident

    def snapshot(self,at=None):
        data=self.configuration();cfg=data['config']
        from datetime import timedelta
        local=(at or datetime.now(timezone.utc)).astimezone(VN)
        start=local.replace(hour=0,minute=0,second=0,microsecond=0)
        if cfg['period']=='month':
            start=start.replace(day=1)
            end=start.replace(year=start.year+1,month=1) if start.month==12 else start.replace(month=start.month+1)
        elif cfg['period']=='week':
            start=start-timedelta(days=start.weekday())
            end=start+timedelta(days=7)
        else:
            end=start+timedelta(days=1)
        rates={r['model']:r for r in cfg['rates']};used=Decimal(0);unknown=unpriced=0;models={}
        with self.metrics.connect() as conn:
            rows=conn.execute('SELECT calls FROM requests WHERE created_at>=? AND created_at<?',
                (start.astimezone(timezone.utc).isoformat(),end.astimezone(timezone.utc).isoformat())).fetchall()
        for row in rows:
            for call in json.loads(row[0]):
                usage=call.get('usage');rate=rates.get(call['model'])
                if usage is None:unknown+=1;continue
                if cfg['mode']=='free' and str(call['model']).startswith('gemini-'):cost=Decimal(0)
                elif (cfg['mode']=='paid' or (cfg['mode']=='free' and _is_paid_only_model(call['model']))) and rate:
                    # Non-prompt total includes visible output and reasoning.
                    non_prompt=(Decimal(usage['total_tokens']-usage['input_tokens'])
                                if 'total_tokens' in usage else Decimal(usage.get('output_tokens',0)))
                    cost=(Decimal(usage['input_tokens'])*Decimal(rate['input_per_million'])+
                          non_prompt*Decimal(rate['output_per_million']))/Decimal(1000000)
                else:unpriced+=1;continue
                used+=cost;models[call['model']]=models.get(call['model'],Decimal(0))+cost
        limit=Decimal(cfg['limit_usd']);pct=used/limit*100
        configured=cfg['mode']!='unconfigured'
        try:
            from ..b1_answering.core.policy import Limits
            limits=Limits.load()
            runtime={k:getattr(limits,k) for k in ('version','model','max_input_tokens','max_output_tokens','max_total_tokens','max_generation_calls','read_timeout_seconds')}
        except Exception:runtime={}
        return {**data,'runtime_limits':runtime,'usage':{'configured':configured,'currency':'USD','period':cfg['period'],
            'starts_at':start.isoformat(),'ends_at':end.isoformat(),'used_usd':str(used),
            'limit_usd':str(limit),'percent':float(pct),'warn_at':cfg['warn_at'],
            'warning':configured and pct>=cfg['warn_at'],'exceeded':configured and used>=limit,
            'unknown_calls':unknown,'unpriced_calls':unpriced,'complete':configured and not(unknown or unpriced),
            'by_model':[{'model':k,'estimated_usd':str(v)} for k,v in sorted(models.items())],
            'enforcement':'HARD_STOP','scope':'SHARED_LIVE_WEB_CHAT' if self.metrics.postgres else 'LOCAL_LIVE_WEB_CHAT'}}

    def check_allowed(self, at=None):
        """Return (allowed, usage_snapshot). Enforces HARD_STOP when an active budget is exceeded."""
        snap = self.snapshot(at)
        cfg = snap['config']
        usage = snap['usage']
        if cfg.get('mode') in ('paid', 'free') and usage.get('exceeded'):
            return False, usage
        return True, usage

    def can_use_paid_model(self, model: str, at=None) -> bool:
        """Allow paid-only fallback models only when a budget + rate entry exist and spend is under limit."""
        snap = self.snapshot(at)
        cfg = snap['config']
        usage = snap['usage']
        if cfg.get('mode') not in ('paid', 'free') or usage.get('exceeded'):
            return False
        return any(r.get('model') == model for r in cfg.get('rates', []))


class CachedBudgetGate:
    """Thread-safe pre-Gemini HARD_STOP gate with short TTL, write-triggered invalidation, and fail-closed DB error handling."""

    def __init__(self, root, ttl_seconds: float = 5.0):
        self.root = root
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._cached = None  # (epoch, expires_at, (allowed, usage))

    def __call__(self):
        now = time.monotonic()
        epoch = _BUDGET_EPOCH
        with self._lock:
            if self._cached is not None and self._cached[0] == epoch and now < self._cached[1]:
                return self._cached[2]
        try:
            result = ApiBudget(self.root).check_allowed()
        except Exception:
            return False, {'enforcement': 'HARD_STOP', 'status': 'unavailable'}
        allowed, usage = result
        # Bypass multi-second stale caching once spend reaches the warning zone (>= warn_at%),
        # narrowing the concurrent overshoot window while keeping epoch-coherent caching below it.
        near_limit = bool(usage.get('warning') or usage.get('exceeded'))
        effective_ttl = 0.25 if near_limit else self.ttl_seconds
        with self._lock:
            self._cached = (_BUDGET_EPOCH, time.monotonic() + effective_ttl, result)
        return result

    def can_use_paid_model(self, model: str) -> bool:
        try:
            return ApiBudget(self.root).can_use_paid_model(model)
        except Exception:
            return False
