import os
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/cosmic_test")
os.environ.setdefault("COSMIC_ADMIN_TOKEN", "phase3-test-token")

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.main import app
from app.database import engine
from app.routers.sql import validate_query

SCHEMA = "project_0123456789abcdef0123456789abcdef"
HEADERS = {"X-Cosmic-Admin-Token": "phase3-test-token"}

def test_select_current_schema_is_allowed():
    assert validate_query("SELECT current_schema() AS project_schema", SCHEMA) is not None

def test_create_table_is_allowed():
    assert validate_query("CREATE TABLE notes (id UUID PRIMARY KEY, body TEXT)", SCHEMA) is not None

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

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client

def test_project_table_rows_and_sql_lifecycle(client):
    created = client.post("/api/projects", headers=HEADERS, json={"name":"Phase 3 Integration Test","region":"Asia Pacific"})
    assert created.status_code == 201, created.text
    project = created.json()
    project_id = project["id"]
    schema = "project_" + project_id.replace("-", "")

    tables = client.get(f"/api/projects/{project_id}/database/tables", headers=HEADERS)
    assert tables.status_code == 200
    assert tables.json()["schema"] == schema
    assert tables.json()["tables"] == []

    table = client.post(f"/api/projects/{project_id}/database/tables", headers=HEADERS, json={
        "name":"items",
        "columns":[
            {"name":"id","type":"uuid","nullable":False,"primary_key":True},
            {"name":"title","type":"text","nullable":False},
            {"name":"quantity","type":"integer","nullable":True}
        ]
    })
    assert table.status_code == 201, table.text

    inserted = client.post(f"/api/projects/{project_id}/database/tables/items/rows", headers=HEADERS, json={"data":{"title":"First item","quantity":3}})
    assert inserted.status_code == 201, inserted.text
    row = inserted.json()["row"]
    row_id = row["id"]
    assert row["title"] == "First item"

    listed = client.get(f"/api/projects/{project_id}/database/tables/items/rows?limit=10&offset=0", headers=HEADERS)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    updated = client.patch(f"/api/projects/{project_id}/database/tables/items/rows/{row_id}", headers=HEADERS, json={"data":{"title":"Updated item"}})
    assert updated.status_code == 200, updated.text
    assert updated.json()["row"]["title"] == "Updated item"

    altered = client.patch(f"/api/projects/{project_id}/database/tables/items/columns/title", headers=HEADERS, json={"new_name":"description"})
    assert altered.status_code == 200, altered.text

    sql = client.post(f"/api/projects/{project_id}/sql/query", headers=HEADERS, json={"query":"SELECT description, quantity FROM items"})
    assert sql.status_code == 200, sql.text
    assert sql.json()["rows"][0][0] == "Updated item"

    denied = client.post(f"/api/projects/{project_id}/sql/query", headers=HEADERS, json={"query":"SELECT * FROM public.projects"})
    assert denied.status_code == 403

    added_column = client.post(f"/api/projects/{project_id}/database/tables/items/columns", headers=HEADERS, json={"name":"notes","type":"text","nullable":True})
    assert added_column.status_code == 201, added_column.text

    dropped_column = client.delete(f"/api/projects/{project_id}/database/tables/items/columns/notes", headers=HEADERS)
    assert dropped_column.status_code == 204

    deleted_row = client.delete(f"/api/projects/{project_id}/database/tables/items/rows/{row_id}", headers=HEADERS)
    assert deleted_row.status_code == 204

    renamed = client.put(f"/api/projects/{project_id}", headers=HEADERS, json={"name":"Phase 3 Renamed Test","region":"Asia Pacific"})
    assert renamed.status_code == 200
    assert client.get(f"/api/projects/{project_id}/database/tables", headers=HEADERS).status_code == 200

    deleted_table = client.delete(f"/api/projects/{project_id}/database/tables/items", headers=HEADERS)
    assert deleted_table.status_code == 204

    deleted_project = client.delete(f"/api/projects/{project_id}", headers=HEADERS)
    assert deleted_project.status_code == 204
    with engine.connect() as connection:
        exists = connection.exec_driver_sql(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            (schema,)
        ).first()
    assert exists is None
