# Phase 11 — Security Hardening

## Application protections

- Exact-origin CORS remains configured through `FRONTEND_ORIGINS`; do not use a wildcard with credentialed requests.
- The API should emit browser security headers: content-type sniffing disabled, frame embedding denied, strict referrer policy, and a restrictive permissions policy. HSTS is emitted only when the request is HTTPS.
- Optional host allowlisting is controlled by `COSMIC_ALLOWED_HOSTS` (comma-separated hostnames). Leave unset only for local development or when the deployment has a separate trusted-host layer.
- Existing JWT sessions, Argon2 password hashing, refresh-token rotation, project membership checks, API-key scopes, expiry/revocation, SQL schema isolation, and Deno permission restrictions remain in force.
- Audit logs intentionally omit request bodies and raw credentials.

## Operational security checklist

1. Store JWT, function-secret encryption, backup encryption, and provider keys only in Railway secrets.
2. Keep API keys scoped to the minimum required read/write permissions and rotate/revoke exposed keys immediately.
3. Restrict the B2 application key to the intended bucket and only the read/write permissions required by the API and backup process.
4. Keep the backup encryption key separate from the backup bucket and preserve a secure offline recovery copy.
5. Review audit and monitoring data after deployments; prune logs only after retention requirements are met.
6. Do not expose SQL editor or project management endpoints without JWT and project-role checks.
7. Keep restore operations manual and target a separate database first.

## Verification

CI compiles the backend, applies every migration to disposable PostgreSQL, and runs backend tests. Production deployment health is checked separately in Railway. A clean CI run is not a penetration test or a proof of zero vulnerabilities.
