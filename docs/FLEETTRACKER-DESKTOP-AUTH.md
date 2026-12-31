# FleetTracker authentication in the FPS overlay branch

Branch: `feature/fps-overlay-foundation`

## Desktop flow implemented

The Pilot App now uses FleetTracker as a native OIDC public client:
- Client ID: `raccoonops-desktop`
- Issuer: `https://auth.reblrac.org/`
- Flow: Authorization Code + PKCE S256
- Loopback callback: `http://127.0.0.1:43821/callback`
- No desktop client secret is embedded or requested.
- Callsign remains a manually entered operational callsign; it is not derived from OIDC claims.
- The existing Flight Password remains in place for flight/group assignment.
- The shared Server Password field has been removed.
- The desktop app holds its RR Operations bearer token in memory only and attempts server-side revocation at app shutdown.

## Required RR Operations server API

The desktop client expects these endpoints on `https://raccoonops.org`:

### POST `/api/auth/desktop/exchange`

Content type: `application/x-www-form-urlencoded`

Request:
- `id_token`: ID token returned by FleetTracker after the desktop PKCE exchange.

The server MUST independently validate the JWT signature against FleetTracker JWKS, issuer, audience exactly equal to `raccoonops-desktop`, expiry, issued-at, and subject. It must not trust client-decoded claims. It must resolve the account by `(issuer, sub)`, require the account to be enabled, and issue a random, short-lived, per-instance RR Operations API token.

Suggested success response:
```json
{
  "access_token": "opaque-random-server-issued-token",
  "expires_in": 3600,
  "subject": "fleettracker-sub",
  "role": "Member",
  "callsign": null
}
```

The server stores the opaque token against the internal account ID resolved from the validated FleetTracker `(issuer, sub)` pair. The Pilot App never sends an account ID or uses callsign as identity. Each app launch creates a unique `client_session_id`; the server binds the registered connection to the authenticated account and that session ID. Only one active Pilot App connection is allowed per account.

### POST `/api/auth/desktop/ping`

Content type: `application/json`

Authorization: `Bearer <access_token>`

Returns `{"authenticated": true}` only for a currently valid desktop bearer session. This is the Pilot App's non-mutating Test Connection check; it does not register a pilot or submit synthetic telemetry.

### POST `/api/auth/desktop/logout`

Content type: `application/json`

Authorization: `Bearer <access_token>`

Revokes only the calling Pilot App instance's server-issued token. Return HTTP 200 after successful revocation; return 401 for an unknown or expired token.

## Existing telemetry routes

After the exchange, the returned RR Operations token is sent as the bearer token to the existing:
- `/telemetry`
- `/api/connect`
- `/api/heartbeat`
- `/api/disconnect`
- `/api/game-status`
- `/api/flight`

The server must require a valid desktop session token on these routes; the legacy shared ingest token is not accepted. The authenticated account is resolved from the bearer token on every request, and the account must match the account bound to the registered `client_session_id`. Keep flight-password/group-assignment behavior separate from identity and role authorization. A second connection for the same account must return HTTP 409 without modifying the first connection. The Pilot App presents that conflict clearly and leaves the existing connection untouched.

## Deployment sequencing

The Pilot App branch requires the matching RR Operations server implementation of desktop exchange/logout and account-bound bearer authentication. Deploy and test the Pilot App update against that server implementation before deploying the server change to production. Do not reintroduce the legacy shared ingest token.
