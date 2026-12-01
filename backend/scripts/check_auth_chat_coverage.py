"""Enforce auth/chat line-coverage targets from coverage.py JSON output.

Usage: python scripts/check_auth_chat_coverage.py coverage.json
Branch coverage is reported separately; no source lines are excluded here.
"""
import argparse
import json
from pathlib import Path

CHAT_FILES = {
    'src/api/routers/research_chat.py', 'src/documents/admin_news_chat.py',
    'src/retrieval_orchestration/live_research.py',
    'src/retrieval_orchestration/web_chat_router.py',
    'src/retrieval_orchestration/postgres_sessions.py',
    'src/retrieval_orchestration/stored_news.py',
    'src/retrieval_orchestration/price_analytics.py',
    'src/retrieval_orchestration/conditional_assessment.py',
    'src/retrieval_orchestration/hybrid_router/decision_engine.py',
    'src/retrieval_orchestration/hybrid_router/parent_metric_scope.py',
}
AUTH_ROUTES = {'src/api/routers/auth.py', 'src/api/routers/admin_users.py'}


def assess(data):
    groups = {'auth': {}, 'chat': {}}
    for path, value in data['files'].items():
        normalized = path.replace('\\', '/')
        normalized = 'src/' + normalized.rsplit('/src/', 1)[-1] if '/src/' in normalized else normalized
        if normalized.startswith('src/auth/') or normalized in AUTH_ROUTES:
            groups['auth'][normalized] = value['summary']
        elif normalized in CHAT_FILES:
            groups['chat'][normalized] = value['summary']
    expected_auth = {'src/auth/' + p.name for p in (Path(__file__).resolve().parents[1] / 'src/auth').glob('*.py')} | AUTH_ROUTES
    results = {}
    for group, threshold, expected in [('auth', 100, expected_auth), ('chat', 85, CHAT_FILES)]:
        files = groups[group]
        missing = sorted(expected - files.keys())
        totals = {k: sum(row.get(k, 0) for row in files.values()) for k in ('covered_lines', 'num_statements', 'covered_branches', 'num_branches')}
        statements = totals['num_statements']
        branches = totals['num_branches']
        results[group] = {**totals, 'line_percent': 100 * totals['covered_lines'] / statements if statements else 0,
            'branch_percent': 100 * totals['covered_branches'] / branches if branches else 100,
            'line_target': threshold, 'missing_modules': missing,
            'passed': not missing and bool(statements) and 100 * totals['covered_lines'] >= threshold * statements}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('coverage_json', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    results = assess(json.loads(args.coverage_json.read_text('utf-8')))
    text = json.dumps(results, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text, 'utf-8')
    return 0 if all(row['passed'] for row in results.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
