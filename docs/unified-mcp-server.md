# Cosmic Backend — Unified MCP Server

Cosmic Backend exposes one Model Context Protocol (MCP) server over Streamable HTTP.

## Endpoint

`https://cosmic-backend-api-production.up.railway.app/mcp/`

Transport: MCP Streamable HTTP. The endpoint is mounted in the existing FastAPI service; no separate Railway service is required. Both `/mcp` and `/mcp/` are accepted without a redirect.

## OAuth 2.1 account authentication

The MCP endpoint uses the Cosmic Backend account system. OpenCode and other OAuth-capable MCP clients should use their built-in **OAuth / browser authentication** option. Do not configure an API key or paste a JWT.

The server implements:
- OAuth 2.1 Authorization Code flow for public clients.
- PKCE with mandatory `S256`.
- OAuth Protected Resource Metadata (RFC 9728).
- Authorization Server Metadata (RFC 8414).
- Dynamic Client Registration (RFC 7591).
- Exact registered redirect URI validation (HTTPS or localhost only).
- Short-lived, resource-audience-bound access JWTs.
- Hashed, single-use authorization codes and rotating refresh tokens.
- Account login throttling and existing project-role enforcement.

Discovery endpoints:
- `/.well-known/oauth-protected-resource`
- `/.well-known/oauth-authorization-server`

OAuth endpoints:
- `POST /oauth/register`
- `GET /oauth/authorize`
- `POST /oauth/authorize/complete`
- `POST /oauth/token`
- `POST /oauth/revoke`

The OAuth login page uses existing Cosmic Backend email/password accounts. OAuth access tokens are scoped to the canonical MCP resource and are also checked by the existing API authorization layer. Passwords, access tokens, and refresh tokens are never logged or placed in URLs.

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

Tools forward requests to the existing REST API, so existing authentication, role, SQL validation, quotas, rate limits, and audit behavior remain authoritative.

## Configuration

Optional backend variables:
- `COSMIC_MCP_API_BASE`: internal API base URL; defaults to `http://127.0.0.1:8000`.
- `COSMIC_PUBLIC_BASE_URL`: public API origin; defaults to the production Railway API origin.
- `COSMIC_MCP_RESOURCE_URL`: canonical MCP resource URI; defaults to the production `/mcp/` endpoint.

No OAuth client secret or new signing secret is required. Existing `JWT_SECRET` signs access tokens. Keep it private and stable.

## Security notes

- Public clients must use PKCE S256; plain PKCE and implicit/password grants are not supported.
- Redirect URIs are checked against the exact URI registered by each OAuth client.
- Authorization codes are stored only as SHA-256 hashes and expire after five minutes.
- Refresh tokens are stored only as SHA-256 hashes and rotated on every refresh.
- Access tokens are signed, short-lived, and bound to the MCP resource audience.
- MCP requests without a valid OAuth bearer token receive HTTP 401 with the protected-resource metadata location.
- Project IDs are validated as UUIDs before requests are forwarded.
- No database connection string, storage provider credentials, or server admin token is exposed through MCP.
