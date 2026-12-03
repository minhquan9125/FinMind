import ast
from pathlib import Path


SRC = Path(__file__).resolve().parents[1] / 'src'


def _imports(path):
    for node in ast.walk(ast.parse((SRC / path).read_text(encoding='utf-8'))):
        if isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield from (alias.name for alias in node.names)


def test_transport_does_not_import_repositories_for_extracted_use_cases():
    for name in ('api/routers/auth.py', 'auth/authorization.py',
                 'api/routers/documents.py', 'api/routers/search.py'):
        assert all('repository' not in mod.split('.') for mod in _imports(name)), name


def test_market_readers_exist_without_calculator_imports():
    for name in ('market_data/analysis_store.py', 'financial/health_repository.py'):
        path = SRC / name
        assert path.is_file(), f'Missing independent reader: {name}'
        assert not {part for mod in _imports(name) for part in mod.split('.')} & {
            'analysis', 'analysis_queries', 'trend', 'health', 'health_db', 'peers', 'routers',
        }, f'{name} imports application or calculation code'


def test_application_modules_do_not_import_http_adapters():
    for name in ('auth/application.py', 'documents/application.py',
                 'documents/search_application.py', 'documents/admin_application.py',
                 'graph/application.py', 'watchlist/application.py'):
        imported = {part for mod in _imports(name) for part in mod.split('.')}
        assert not imported & {'fastapi', 'starlette', 'routers', 'authorization'}, name


def test_watchlist_controller_has_no_sql_calls():
    tree = ast.parse((SRC / 'api/routers/watchlist.py').read_text(encoding='utf-8'))
    assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr in {'fetch', 'fetchval', 'execute'}
                   for node in ast.walk(tree))


def test_watchlist_and_admin_controllers_delegate_store_operations():
    assert 'repository' not in set(_imports('api/routers/watchlist.py'))
    path = SRC / 'api/routers/admin_ingestion.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    assert 'Queue' not in set(_imports('api/routers/admin_ingestion.py'))
    assert not any(
        isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name) and node.value.func.id == 'queue'
        for node in ast.walk(tree)
    )


def test_admin_users_and_market_price_controllers_delegate_storage():
    assert not {'repository', 'admin_users'} & set(_imports('api/routers/admin_users.py'))
    market = ast.parse((SRC / 'api/routers/market_data.py').read_text(encoding='utf-8'))
    for node in market.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name not in {'get_stored_ohlcv', 'get_ohlcv', 'get_index_history'}:
            continue
        assert not any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                       and isinstance(call.func.value, ast.Name) and call.func.value.id == 'repository'
                       for call in ast.walk(node)), node.name


def test_hybrid_router_delegates_corpus_reads():
    path = SRC / 'api/routers/hybrid_router.py'
    tree = ast.parse(path.read_text(encoding='utf-8'))
    assert 'Queue' not in set(_imports('api/routers/hybrid_router.py'))
    assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr in {'fetch', 'fetchval'} for node in ast.walk(tree))


def test_admin_and_market_routes_leave_source_policy_in_use_cases():
    admin_imports = set(_imports('api/routers/admin_ingestion.py'))
    assert not admin_imports & {'KeyStore', 'ApiBudget', 'list_versions', 'list_documents', 'switch_serving'}
    market = ast.parse((SRC / 'api/routers/market_data.py').read_text(encoding='utf-8'))
    for node in market.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in {'get_market_news', 'get_news'}:
            assert not any(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                           and call.func.attr == 'get_news' for call in ast.walk(node)), node.name
