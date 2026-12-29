# Corner Shop

A small online shop. It needs Python 3.11 and Node 24, and no other packages.

| Folder | What it holds |
|---|---|
| `frontend/` | The shop page: basket, forms and API calls (JavaScript) |
| `backend/api/` | HTTP server, routes and sign-in (Python) |
| `backend/services/` | Business rules: orders, payments, prices, stock and customers (Python) |
| `backend/db/` | SQLite connection, queries and SQL migrations |
| `worker/` | Sends order emails in the background (TypeScript) |
| `ops/` | Database backup (shell) |

Run it with `python3 -m backend.api.server`, then open http://127.0.0.1:8090.
Run the worker with `node worker/src/main.ts`.
