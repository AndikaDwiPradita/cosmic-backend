# Cosmic Backend — Unified MCP Server

Cosmic Backend exposes one Model Context Protocol (MCP) server over Streamable HTTP.

## Endpoint

`https://cosmic-backend-api-production.up.railway.app/mcp`

Transport: MCP Streamable HTTP. The endpoint is mounted in the existing FastAPI service; no separate Railway service is required.

## Authentication

Connect with a Cosmic Backend account access token using:

`Authorization: Bearer <COSMIC_ACCESS_TOKEN>`

For project REST operations, provide a project API key using `X-API-Key: cos_live_...` (or a Bearer API key where the underlying REST API supports it). Management operations continue to enforce the existing JWT and project-role checks. The MCP server does not create an admin-token bypass and does not persist caller credentials.

Never put access tokens or API keys in tool arguments or prompts. Configure them in the MCP client's secure connection headers.

## Available tools

| Area | Tools |
|---|---|
| Health | `health` |
| Projects | `list_projects`, `create_project`, `rename_project`, `delete_project` |
| Database | `list_tables`, `create_table`, `delete_table`, `run_sql` |
| REST data | `list_rest_rows`, `insert_rest_row`, `update_rest_row`, `delete_rest_row` |
| Storage | `list_storage_buckets`, `create_storage_bucket`, `list_storage_objects` |
| API keys | `list_api_keys`, `create_api_key`, `revoke_api_key` |
| Edge Functions | `list_edge_functions`, `create_edge_function`, `invoke_edge_function` |
| Monitoring | `monitoring_overview`, `audit_logs` |

Tools forward requests to the existing REST API, so the existing authentication, role, scope, SQL validation, quotas, rate limits, and audit behavior remain authoritative.

## Configuration

Optional backend variable:

- `COSMIC_MCP_API_BASE`: internal API base URL; defaults to `http://127.0.0.1:8000`.

No new secret is required. Existing `JWT_SECRET`, project API key hashing, storage credentials, and Edge Function encryption configuration remain unchanged.

## Client configuration example

For clients that accept MCP server URL and headers:

- URL: `https://cosmic-backend-api-production.up.railway.app/mcp`
- Header: `Authorization: Bearer <your access token>`

For REST data tools, use a project API key with the required read/write scopes as `X-API-Key`.

## Security notes

- Project IDs are validated as UUIDs before requests are forwarded.
- The MCP layer only forwards to the local `/api/` and `/v1/` routes.
- No database connection string or storage provider credentials are exposed as tools.
- Destructive actions such as project deletion, table deletion, row deletion, and API-key revocation call the existing protected API endpoints.
- API key creation returns its raw secret once, matching the existing API behavior.
