# Phase 12 — Dashboard & Developer Experience

## Dashboard direction

The dashboard is the control plane for the existing project-scoped services: authentication and membership, PostgreSQL tables/SQL, REST API keys, Object Storage, Realtime, Edge Functions, Monitoring, Audit, and Backup operations.

## Current UI boundary

The current frontend is a static HTML/CSS/JavaScript dashboard served by Vercel. Project and database workflows are already connected to the API. Platform modules should call the authenticated project management endpoints and show their actual state; never display hard-coded "active" or fabricated usage figures.

## Developer experience requirements

- Keep project context visible and enforce project selection before showing project-scoped resources.
- Reuse the existing access-token refresh flow and same-origin Vercel API proxy.
- Display loading, empty, permission-denied, provider-not-configured, and network-error states distinctly.
- Never render API key values again after their one-time creation response.
- Never expose storage provider credentials or encrypted function secrets.
- Document REST, Realtime, and Edge Function authentication and examples alongside the dashboard.
- Make navigation and data tables responsive for mobile screens.
