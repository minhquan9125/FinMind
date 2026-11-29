from src.documents.pg_state import Row, _sql


def test_rows_keep_mapping_and_positional_access():
    row = Row({'id': 'a', 'status': 'QUEUED'})
    assert dict(row) == {'id': 'a', 'status': 'QUEUED'}
    assert tuple(row) == ('a', 'QUEUED')
    assert row[0] == row['id']


def test_qmark_and_json_paths_translate_without_touching_literals():
    sql = _sql("SELECT json_extract(a.payload,'$.extraction.parent_article_id') FROM articles a WHERE a.id=? AND a.status='?' ")
    assert "a.payload #>> '{extraction,parent_article_id}'" in sql
    assert 'a.id=$1' in sql
    assert "a.status='?'" in sql


def test_json_arrays_and_numeric_usage_translate():
    sql = _sql("SELECT sum(json_extract(j.value,'$.usage.input_tokens')) FROM requests r,json_each(r.calls) j WHERE created_at>=?")
    assert 'jsonb_array_elements_text(r.calls) AS j(value)' in sql
    assert "j.value::jsonb #>> '{usage,input_tokens}'" in sql
    assert '::integer' in sql
    assert 'created_at>=$1' in sql


def test_job_article_array_and_boolean_predicate_translate():
    sql = _sql("SELECT 1 FROM jobs j,json_each(j.details,'$.article_ids') member WHERE member.value=? AND enabled=0")
    assert "jsonb_array_elements_text(j.details #> '{article_ids}') AS member(value)" in sql
    assert 'member.value=$1' in sql
    assert 'enabled=false' in sql


def test_json_each_without_alias_preserves_where():
    sql = _sql('SELECT 1 FROM json_each(requests.companies) WHERE value=?')
    assert 'AS member(value) WHERE value=$1' in sql


def test_insert_ignore_and_version_order_translate():
    assert _sql('INSERT OR IGNORE INTO requests(id) VALUES(?)') == 'INSERT INTO requests(id) VALUES($1) ON CONFLICT DO NOTHING'
    assert _sql('SELECT * FROM budget_versions ORDER BY rowid DESC LIMIT ?') == 'SELECT * FROM budget_versions ORDER BY version_seq DESC LIMIT $1'
