import os
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/cosmic_test")
os.environ.setdefault("JWT_SECRET", "test-only-jwt-secret-with-at-least-32-characters")
os.environ.setdefault("COOKIE_SECURE", "false")

import pytest
from uuid import UUID
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.database import engine, SessionLocal
from app.models import ProjectMember
from app.routers.sql import validate_query

SCHEMA = "project_0123456789abcdef0123456789abcdef"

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

def register(client, email="owner@example.com"):
    response = client.post("/api/auth/register", json={
        "email": email, "password": "a-very-strong-password", "display_name": "Cosmic Owner"
    })
    assert response.status_code == 201, response.text
    return response.json()

def auth_headers(payload):
    return {"Authorization": "Bearer " + payload["access_token"]}

def test_public_registration_login_profile_and_refresh(client):
    user = register(client, "auth@example.com")
    headers = auth_headers(user)
    profile = client.get("/api/auth/me", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["email"] == "auth@example.com"
    changed = client.patch("/api/auth/me", headers=headers, json={"display_name": "Updated Name"})
    assert changed.status_code == 200
    assert changed.json()["display_name"] == "Updated Name"
    assert client.post("/api/auth/register", json={
        "email": "auth@example.com", "password": "a-very-strong-password", "display_name": "Duplicate"
    }).status_code == 409
    login = client.post("/api/auth/login", json={"email": "auth@example.com", "password": "a-very-strong-password"})
    assert login.status_code == 200
    assert login.cookies.get("cosmic_refresh")
    refreshed = client.post("/api/auth/refresh", cookies=login.cookies)
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"] != login.json()["access_token"]
    assert refreshed.cookies.get("cosmic_refresh") != login.cookies.get("cosmic_refresh")
    assert client.post("/api/auth/logout", cookies=refreshed.cookies).status_code == 204

def test_project_table_rows_and_sql_lifecycle(client):
    user = register(client)
    headers = auth_headers(user)
    created = client.post("/api/projects", headers=headers, json={"name":"Phase 4 Integration Test","region":"Asia Pacific"})
    assert created.status_code == 201, created.text
    project = created.json()
    project_id = project["id"]
    schema = "project_" + project_id.replace("-", "")

    tables = client.get(f"/api/projects/{project_id}/database/tables", headers=headers)
    assert tables.status_code == 200
    assert tables.json()["schema"] == schema
    assert tables.json()["tables"] == []

    table = client.post(f"/api/projects/{project_id}/database/tables", headers=headers, json={
        "name":"items","columns":[
            {"name":"id","type":"uuid","nullable":False,"primary_key":True},
            {"name":"title","type":"text","nullable":False},
            {"name":"quantity","type":"integer","nullable":True}
        ]
    })
    assert table.status_code == 201, table.text
    inserted = client.post(f"/api/projects/{project_id}/database/tables/items/rows", headers=headers, json={"data":{"title":"First item","quantity":3}})
    assert inserted.status_code == 201, inserted.text
    row_id = inserted.json()["row"]["id"]
    listed = client.get(f"/api/projects/{project_id}/database/tables/items/rows?limit=10&offset=0", headers=headers)
    assert listed.status_code == 200 and listed.json()["total"] == 1
    updated = client.patch(f"/api/projects/{project_id}/database/tables/items/rows/{row_id}", headers=headers, json={"data":{"title":"Updated item"}})
    assert updated.status_code == 200
    altered = client.patch(f"/api/projects/{project_id}/database/tables/items/columns/title", headers=headers, json={"new_name":"description"})
    assert altered.status_code == 200
    sql = client.post(f"/api/projects/{project_id}/sql/query", headers=headers, json={"query":"SELECT description, quantity FROM items"})
    assert sql.status_code == 200 and sql.json()["rows"][0][0] == "Updated item"
    denied = client.post(f"/api/projects/{project_id}/sql/query", headers=headers, json={"query":"SELECT * FROM public.projects"})
    assert denied.status_code == 403
    assert client.post(f"/api/projects/{project_id}/database/tables/items/columns", headers=headers, json={"name":"notes","type":"text","nullable":True}).status_code == 201
    assert client.delete(f"/api/projects/{project_id}/database/tables/items/columns/notes", headers=headers).status_code == 204
    assert client.delete(f"/api/projects/{project_id}/database/tables/items/rows/{row_id}", headers=headers).status_code == 204
    renamed = client.put(f"/api/projects/{project_id}", headers=headers, json={"name":"Phase 4 Renamed Test","region":"Asia Pacific"})
    assert renamed.status_code == 200
    assert client.delete(f"/api/projects/{project_id}/database/tables/items", headers=headers).status_code == 204
    assert client.delete(f"/api/projects/{project_id}", headers=headers).status_code == 204
    with engine.connect() as connection:
        exists = connection.exec_driver_sql("SELECT 1 FROM information_schema.schemata WHERE schema_name = %s", (schema,)).first()
    assert exists is None

def test_users_cannot_access_other_users_projects(client):
    owner = register(client, "isolation-owner@example.com")
    outsider = register(client, "isolation-outsider@example.com")
    created = client.post("/api/projects", headers=auth_headers(owner), json={"name":"Private project","region":"Asia Pacific"})
    project_id = created.json()["id"]
    assert client.get("/api/projects", headers=auth_headers(outsider)).json() == []
    assert client.get(f"/api/projects/{project_id}/database/tables", headers=auth_headers(outsider)).status_code == 404
    assert client.delete(f"/api/projects/{project_id}", headers=auth_headers(outsider)).status_code == 404
    assert client.delete(f"/api/projects/{project_id}", headers=auth_headers(owner)).status_code == 204

def test_viewer_role_is_read_only(client):
    owner = register(client, "role-owner@example.com")
    viewer = register(client, "role-viewer@example.com")
    created = client.post("/api/projects", headers=auth_headers(owner), json={"name":"Role test","region":"Asia Pacific"})
    project_id = created.json()["id"]
    with SessionLocal() as db:
        db.add(ProjectMember(project_id=project_id, user_id=UUID(viewer["user"]["id"]), role="Viewer"))
        db.commit()
    assert client.get(f"/api/projects/{project_id}/database/tables", headers=auth_headers(viewer)).status_code == 200
    assert client.post(f"/api/projects/{project_id}/database/tables", headers=auth_headers(viewer), json={"name":"blocked","columns":[{"name":"id","type":"uuid","primary_key":True}]}).status_code == 403
    assert client.delete(f"/api/projects/{project_id}", headers=auth_headers(viewer)).status_code == 403
    assert client.delete(f"/api/projects/{project_id}", headers=auth_headers(owner)).status_code == 204

def test_project_member_role_management(client):
    owner = register(client, "member-owner@example.com")
    admin = register(client, "member-admin@example.com")
    developer = register(client, "member-developer@example.com")
    viewer = register(client, "member-viewer@example.com")
    created = client.post("/api/projects", headers=auth_headers(owner), json={"name":"Member management","region":"Asia Pacific"})
    project_id = created.json()["id"]
    add_admin = client.post(f"/api/projects/{project_id}/members", headers=auth_headers(owner), json={"email":"member-admin@example.com","role":"Admin"})
    assert add_admin.status_code == 201, add_admin.text
    admin_member_id = add_admin.json()["id"]
    add_dev = client.post(f"/api/projects/{project_id}/members", headers=auth_headers(admin), json={"email":"member-developer@example.com","role":"Developer"})
    assert add_dev.status_code == 201
    assert client.post(f"/api/projects/{project_id}/members", headers=auth_headers(admin), json={"email":"member-viewer@example.com","role":"Admin"}).status_code == 403
    assert client.get(f"/api/projects/{project_id}/members", headers=auth_headers(developer)).status_code == 403
    assert client.get(f"/api/projects/{project_id}/members", headers=auth_headers(admin)).status_code == 200
    assert client.delete(f"/api/projects/{project_id}/members/{admin_member_id}", headers=auth_headers(admin)).status_code == 403
    assert client.delete(f"/api/projects/{project_id}/members/{admin_member_id}", headers=auth_headers(owner)).status_code == 204
    assert client.delete(f"/api/projects/{project_id}", headers=auth_headers(owner)).status_code == 204

def test_password_change_revokes_all_existing_tokens(client):
    register(client, "password-change@example.com")
    login = client.post("/api/auth/login", json={
        "email": "password-change@example.com",
        "password": "a-very-strong-password",
    })
    assert login.status_code == 200
    old_access = login.json()["access_token"]
    old_refresh = login.cookies.get("cosmic_refresh")
    changed = client.post(
        "/api/auth/password",
        headers={"Authorization": "Bearer " + old_access},
        cookies=login.cookies,
        json={"current_password": "a-very-strong-password", "new_password": "another-strong-password"},
    )
    assert changed.status_code == 204
    assert client.get("/api/auth/me", headers={"Authorization": "Bearer " + old_access}).status_code == 401
    assert client.post("/api/auth/refresh", cookies={"cosmic_refresh": old_refresh}).status_code == 401
    assert client.post("/api/auth/login", json={
        "email": "password-change@example.com", "password": "a-very-strong-password"
    }).status_code == 401
    new_login = client.post("/api/auth/login", json={
        "email": "password-change@example.com", "password": "another-strong-password"
    })
    assert new_login.status_code == 200

def test_login_rate_limit_returns_429(client):
    register(client, "rate-limit@example.com")
    payload = {"email": "rate-limit@example.com", "password": "incorrect-password"}
    for _ in range(5):
        assert client.post("/api/auth/login", json=payload).status_code == 401
    limited = client.post("/api/auth/login", json=payload)
    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "900"


def test_ai_proxy_requires_authentication(client):
    assert client.get("/api/ai/models").status_code == 401


def test_ai_proxy_requires_server_side_provider_key(client, monkeypatch):
    user = register(client, "ai-proxy@example.com")
    monkeypatch.delenv("9ROUTER_API_KEY", raising=False)
    response = client.get("/api/ai/models", headers=auth_headers(user))
    assert response.status_code == 503
    assert response.json()["detail"] == "AI provider is not configured on the server"
