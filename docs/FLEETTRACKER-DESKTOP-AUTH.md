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

The server MUST independently validate the JWT signature against FleetTracker JWKS, issuer, audience exactly equal to `raccoonops-desktop`, expiry, issued-at, and subject. It must not trust client-decoded claims. It must resolve the account by `(issuer, sub)`, require the account to be enabled, and issue a random, short-lived, per-installation RR Operations API token.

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

The server should store only a hash of the opaque token, associate it with account ID and a unique app-session ID, and expire/revoke it independently per Pilot App instance.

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

The server must accept a valid desktop session token on these routes in place of the legacy shared ingest token. Keep the existing flight-password/group-assignment behavior separate from identity and role authorization.

## Deployment sequencing

The Pilot App branch is not production-ready until the server implements the desktop exchange/logout endpoints and recognizes the resulting per-instance bearer tokens on the existing telemetry routes. Do not remove the legacy ingest-token path until the updated Pilot App is deployed and verified.
