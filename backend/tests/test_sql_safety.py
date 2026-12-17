import os
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://cosmic:cosmic@localhost:5432/cosmic_test")

import pytest
from fastapi import HTTPException

from app.routers.sql import validate_query

SCHEMA = "project_0123456789abcdef0123456789abcdef"

def test_select_current_schema_is_allowed():
    node = validate_query("SELECT current_schema() AS project_schema", SCHEMA)
    assert node is not None

def test_create_table_is_allowed():
    node = validate_query("CREATE TABLE notes (id UUID PRIMARY KEY, body TEXT)", SCHEMA)
    assert node is not None

def test_cross_schema_reference_is_rejected():
    with pytest.raises(HTTPException) as exc:
        validate_query("SELECT * FROM public.projects", SCHEMA)
    assert exc.value.status_code == 403

def test_other_project_schema_is_rejected():
    with pytest.raises(HTTPException):
        validate_query("SELECT * FROM project_ffffffffffffffffffffffffffffffff.notes", SCHEMA)

def test_multiple_statements_are_rejected():
    with pytest.raises(HTTPException) as exc:
        validate_query("SELECT 1; SELECT 2", SCHEMA)
    assert exc.value.status_code == 422

def test_alter_statement_is_rejected_in_sql_editor():
    with pytest.raises(HTTPException) as exc:
        validate_query("ALTER TABLE notes SET SCHEMA public", SCHEMA)
    assert exc.value.status_code == 403

def test_sensitive_functions_are_rejected():
    with pytest.raises(HTTPException) as exc:
        validate_query("SELECT pg_sleep(1)", SCHEMA)
    assert exc.value.status_code == 403

def test_select_into_is_rejected():
    with pytest.raises(HTTPException) as exc:
        validate_query("SELECT 1 INTO public.leaked_table", SCHEMA)
    assert exc.value.status_code == 403
