"""Unified Model Context Protocol server for Cosmic Backend.

The MCP endpoint forwards authenticated tool calls to the existing REST API.
It never stores or accepts a separate admin token.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx
from mcp.server.fastmcp import Context, FastMCP

mcp = FastMCP(
    "Cosmic Backend",
    instructions=(
        "Tools for managing Cosmic Backend projects, PostgreSQL workspaces, REST data, "
        "storage, API keys, Edge Functions, monitoring, and audit logs. "
        "The MCP transport authenticates users through Cosmic Backend OAuth 2.1 browser login. "
        "The resulting short-lived bearer token is forwarded to the existing API, which "
        "continues to enforce account and project-role permissions. Project API keys are "
        "not required for management tools."
    ),
)
API_BASE = os.getenv("COSMIC_MCP_API_BASE", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT = httpx.Timeout(30.0, connect=5.0)


def _auth_headers(ctx: Context) -> dict[str, str]:
    request = ctx.request_context.request
    incoming = request.headers
    headers: dict[str, str] = {}
    for name in ("authorization", "x-api-key", "content-type"):
        value = incoming.get(name)
        if value:
            headers[name] = value
    if not headers.get("authorization") and not headers.get("x-api-key"):
        raise ValueError(
            "Authentication required. Connect with Authorization: Bearer <Cosmic JWT> "
            "or X-API-Key: <project API key>."
        )
    return headers


async def _api(ctx: Context, method: str, path: str, *,
               params: dict[str, Any] | None = None,
               payload: dict[str, Any] | None = None) -> Any:
    if not path.startswith(("/api/", "/v1/")) or ".." in path:
        raise ValueError("Invalid internal API path")
    headers = _auth_headers(ctx)
    async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
        response = await client.request(
            method, path, headers=headers, params=params, json=payload
        )
    if response.status_code == 204:
        return {"success": True}
    try:
        data = response.json()
    except ValueError:
        data = {"detail": response.text[:1000]}
    if response.is_error:
        detail = data.get("detail", data) if isinstance(data, dict) else data
        raise RuntimeError(f"Cosmic Backend API returned HTTP {response.status_code}: {detail}")
    return data


def _project(project_id: str) -> str:
    return str(UUID(project_id))


def _segment(value: str) -> str:
    return quote(value, safe="")


@mcp.tool()
async def list_projects(ctx: Context) -> Any:
    """List projects accessible to the authenticated account."""
    return await _api(ctx, "GET", "/api/projects")


@mcp.tool()
async def create_project(ctx: Context, name: str, region: str = "us-east") -> Any:
    """Create a project and provision its isolated PostgreSQL schema."""
    return await _api(ctx, "POST", "/api/projects", payload={"name": name, "region": region})


@mcp.tool()
async def rename_project(ctx: Context, project_id: str, name: str, region: str = "us-east") -> Any:
    """Update a project name and region. Requires Owner or Admin access."""
    return await _api(ctx, "PUT", f"/api/projects/{_project(project_id)}",
                      payload={"name": name, "region": region})


@mcp.tool()
async def delete_project(ctx: Context, project_id: str) -> Any:
    """Permanently delete a project and its isolated database schema. Owner only."""
    return await _api(ctx, "DELETE", f"/api/projects/{_project(project_id)}")


@mcp.tool()
async def list_tables(ctx: Context, project_id: str) -> Any:
    """List tables and column metadata in a project's private database schema."""
    return await _api(ctx, "GET", f"/api/projects/{_project(project_id)}/database/tables")


@mcp.tool()
async def create_table(ctx: Context, project_id: str, name: str,
                       columns: list[dict[str, Any]]) -> Any:
    """Create a table. Each column accepts name, type, nullable, and primary_key."""
    return await _api(ctx, "POST", f"/api/projects/{_project(project_id)}/database/tables",
                      payload={"name": name, "columns": columns})


@mcp.tool()
async def delete_table(ctx: Context, project_id: str, table_name: str) -> Any:
    """Delete a table from the selected project's private schema."""
    return await _api(ctx, "DELETE",
                      f"/api/projects/{_project(project_id)}/database/tables/{_segment(table_name)}")


@mcp.tool()
async def run_sql(ctx: Context, project_id: str, query: str) -> Any:
    """Run one SQL statement against the project's isolated schema; server-side SQL safety rules apply."""
    return await _api(ctx, "POST", f"/api/projects/{_project(project_id)}/sql/query",
                      payload={"query": query})


@mcp.tool()
async def list_rest_rows(ctx: Context, project_id: str, table_name: str,
                         limit: int = 100, offset: int = 0) -> Any:
    """Read rows through the project REST API. Requires a project API key with read scope."""
    return await _api(ctx, "GET",
                      f"/v1/projects/{_project(project_id)}/rest/{_segment(table_name)}",
                      params={"limit": limit, "offset": offset})


@mcp.tool()
async def insert_rest_row(ctx: Context, project_id: str, table_name: str,
                          data: dict[str, Any]) -> Any:
    """Insert a row through the project REST API. Requires a project API key with write scope."""
    return await _api(ctx, "POST",
                      f"/v1/projects/{_project(project_id)}/rest/{_segment(table_name)}",
                      payload=data)


@mcp.tool()
async def update_rest_row(ctx: Context, project_id: str, table_name: str,
                          row_id: str, data: dict[str, Any]) -> Any:
    """Update a row through the project REST API. Requires a project API key with write scope."""
    return await _api(ctx, "PATCH",
                      f"/v1/projects/{_project(project_id)}/rest/{_segment(table_name)}/{_segment(row_id)}",
                      payload=data)


@mcp.tool()
async def delete_rest_row(ctx: Context, project_id: str, table_name: str, row_id: str) -> Any:
    """Delete a row through the project REST API. Requires a project API key with write scope."""
    return await _api(ctx, "DELETE",
                      f"/v1/projects/{_project(project_id)}/rest/{_segment(table_name)}/{_segment(row_id)}")


@mcp.tool()
async def list_storage_buckets(ctx: Context, project_id: str) -> Any:
    """List logical storage buckets belonging to a project. JWT Owner/Admin/Developer access."""
    return await _api(ctx, "GET", f"/api/projects/{_project(project_id)}/storage/buckets")


@mcp.tool()
async def create_storage_bucket(ctx: Context, project_id: str, name: str) -> Any:
    """Create a logical storage bucket for a project."""
    return await _api(ctx, "POST", f"/api/projects/{_project(project_id)}/storage/buckets",
                      payload={"name": name})


@mcp.tool()
async def list_storage_objects(ctx: Context, project_id: str, bucket_name: str,
                               prefix: str | None = None, limit: int = 100,
                               offset: int = 0) -> Any:
    """List object metadata in a bucket. Does not return file bytes."""
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if prefix is not None:
        params["prefix"] = prefix
    return await _api(ctx, "GET",
                      f"/api/projects/{_project(project_id)}/storage/buckets/{_segment(bucket_name)}/objects",
                      params=params)


@mcp.tool()
async def list_api_keys(ctx: Context, project_id: str) -> Any:
    """List API key metadata. Raw key values are never returned by this operation."""
    return await _api(ctx, "GET", f"/api/projects/{_project(project_id)}/api-keys")


@mcp.tool()
async def create_api_key(ctx: Context, project_id: str, name: str,
                         scopes: list[str] | None = None,
                         rate_limit_per_minute: int = 120,
                         expires_in_days: int | None = None) -> Any:
    """Create a project API key. The raw secret is returned once; store it securely."""
    payload: dict[str, Any] = {
        "name": name, "scopes": scopes or ["read", "write"],
        "rate_limit_per_minute": rate_limit_per_minute,
    }
    if expires_in_days is not None:
        payload["expires_in_days"] = expires_in_days
    return await _api(ctx, "POST", f"/api/projects/{_project(project_id)}/api-keys",
                      payload=payload)


@mcp.tool()
async def revoke_api_key(ctx: Context, project_id: str, key_id: str) -> Any:
    """Revoke a project API key immediately."""
    return await _api(ctx, "DELETE",
                      f"/api/projects/{_project(project_id)}/api-keys/{_project(key_id)}")


@mcp.tool()
async def list_edge_functions(ctx: Context, project_id: str) -> Any:
    """List Edge Functions configured for a project."""
    return await _api(ctx, "GET", f"/api/projects/{_project(project_id)}/functions")


@mcp.tool()
async def create_edge_function(ctx: Context, project_id: str, name: str,
                               slug: str, code: str, enabled: bool = True) -> Any:
    """Create a JavaScript/TypeScript Edge Function."""
    return await _api(ctx, "POST", f"/api/projects/{_project(project_id)}/functions",
                      payload={"name": name, "slug": slug, "code": code, "enabled": enabled})


@mcp.tool()
async def invoke_edge_function(ctx: Context, project_id: str, slug: str,
                               method: str = "POST",
                               body: dict[str, Any] | None = None) -> Any:
    """Invoke an enabled Edge Function using the supplied project API key."""
    method = method.upper()
    if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
        raise ValueError("Unsupported HTTP method")
    return await _api(ctx, method,
                      f"/v1/functions/{_project(project_id)}/{_segment(slug)}",
                      payload=body if method not in {"GET", "DELETE"} else None)


@mcp.tool()
async def monitoring_overview(ctx: Context, project_id: str, hours: int = 24) -> Any:
    """Read API and Edge Function usage metrics for the requested number of hours."""
    return await _api(ctx, "GET",
                      f"/api/projects/{_project(project_id)}/monitoring/overview",
                      params={"hours": hours})


@mcp.tool()
async def audit_logs(ctx: Context, project_id: str,
                     limit: int = 100, offset: int = 0) -> Any:
    """Read project audit events. Owner/Admin access is enforced by the API."""
    return await _api(ctx, "GET",
                      f"/api/projects/{_project(project_id)}/monitoring/audit",
                      params={"limit": limit, "offset": offset})


@mcp.tool()
async def health(ctx: Context) -> Any:
    """Check Cosmic Backend API and database health."""
    # Health is intentionally public, but the MCP endpoint itself remains authenticated.
    _auth_headers(ctx)
    async with httpx.AsyncClient(base_url=API_BASE, timeout=TIMEOUT) as client:
        response = await client.get("/health")
    response.raise_for_status()
    return response.json()


mcp_http_app = mcp.streamable_http_app()
