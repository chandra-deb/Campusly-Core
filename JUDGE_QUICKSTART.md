# CAMS Judge Quickstart

This document provides the fastest ways to run and evaluate the CAMS project.

## Recommended Order

1. Path A: Hosted Demo (fastest, zero setup)
2. Path B: Local One-Command Run (full backup)
3. Path C: Native Mobile Validation (if requested)

---

## Path A - Hosted Demo (Primary)

Use this path during judging whenever internet access is available.

1. Open the hosted app URL provided by the team.
2. Open hosted API docs URL.
3. Login with provided demo accounts.
4. Walk through role-based features (Admin, President, Student).

> Team note: Fill in hosted URLs and demo credentials before submission.

### Hosted URLs (to fill)

- Frontend: `TODO`
- Backend API docs: `TODO`

### Demo Credentials (to fill)

- Admin: `TODO`
- President: `TODO`
- Student: `TODO`

---

## Path B - Local One-Command Run (Backup)

Use this if hosted demo is unavailable or judges ask for local execution.

### Prerequisites

- Docker + Docker Compose
- Node.js + npm

### Start Everything

From project root:

```bash
./start-local.sh
```

What this does:

1. Builds backend services from local source (no backend image pull)
2. Starts db, redis, backend, worker, evaluation worker
3. Starts frontend web in background
4. Uses frontend API base URL: `http://localhost:8000/api`

### Open URLs

- Frontend Web: http://localhost:19006
- Backend API: http://localhost:8000
- Backend API docs: http://localhost:8000/docs

### Stop Everything

```bash
./stop-local.sh
```

### Full Reset (including DB/Redis volumes)

```bash
./stop-local.sh --volumes
```

### Useful Variants

Backend only (no frontend web):

```bash
./start-local.sh --backend-only
```

Custom frontend port:

```bash
./start-local.sh --frontend-web-port 19007
```

Custom frontend API URL:

```bash
./start-local.sh --frontend-api-base-url http://localhost:8000/api
```

---

## Path C - Native Mobile Validation via Expo Go (Optional)

Use this only if judges specifically request real-device validation.

### Why this path

This avoids local network and localhost setup complexity for smartphones.
The mobile app connects to the hosted dev API by default.

### Steps

1. Judge installs Expo Go on phone (Android/iOS).
2. From project root, start Expo with tunnel:

```bash
cd cams-react-native
npm start -- --tunnel
```

3. Judge scans the QR code shown in terminal/browser using Expo Go.

### API behavior

- Default: app uses hosted dev API configured in the frontend.
- Optional override if needed:

```bash
cd cams-react-native
EXPO_PUBLIC_API_BASE_URL=https://your-hosted-api.example.com/api npm start -- --tunnel
```

> Note: Do not use localhost backend for physical-device judging unless you intentionally configure LAN routing and CORS for the laptop host.

---

## 2-Minute Smoke Checklist

1. Open frontend and login successfully.
2. Open API docs page successfully.
3. Verify at least one authenticated endpoint returns data.
4. Verify one student flow (view/register activity).
5. Verify one president/admin flow (management endpoint).

---

## Troubleshooting

### Frontend port conflict

The start script auto-kills conflicting process on frontend web port.
If needed, run:

```bash
./start-local.sh --frontend-web-port 19007
```

### Docker build logs mention image naming/unpacking

Local mode uses local image tags:

- `cams-backend:local`
- `cams-worker:local`
- `cams-evaluation-worker:local`

This is local build export/tag behavior, not backend registry pull.

### Backend fails to start

Check logs:

```bash
docker compose logs --tail=200 backend
```

Then restart:

```bash
./stop-local.sh
./start-local.sh
```

---

## Submission Tips

1. Keep Path A (hosted) as primary demo route.
2. Keep Path B (local scripts) as reliable fallback.
3. Keep Path C only as optional evidence for native capability.
4. Include a short role-based demo script for consistent judging.
