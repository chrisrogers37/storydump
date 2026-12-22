### Changed

- **The API runs on fastapi 0.165.2.** It was 0.136.1. fastapi now asks for `opentelemetry-api`, which records nothing here because no telemetry provider is set up; starlette stays at 1.11.2. In this version a route under a router has its path without the router's prefix (`/invitations/{token}/accept`), and the context fastapi matched it in has the whole one (`/api/v1/invitations/{token}/accept`). `loggable_path` reads the path from that context, so it returns the same paths as before.

### Tests

- **The tests that check every API route walk into the routers the app includes.** `app.routes` lists those routers now, not their routes. A shared helper, `api_routes`, returns every route with its whole path and fails when there is none, and the two tests that tie the token allowlist to the routes also fail if they checked none.
