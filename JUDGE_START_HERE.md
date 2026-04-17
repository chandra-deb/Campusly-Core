# CAMS - Local Run Guide (For Judges)

This guide provides three practical run paths for evaluation.

- **Path 1 (Recommended & Fastest)**: Local Web Frontend -> Live Dev Backend (Zero Docker Required).
- **Path 2 (Mobile)**: Expo Go -> Live Dev Backend (For physical Android testing).
- **Path 3 (Deep Dive)**: Full Local Stack (Backend + DB + Redis + Web all running locally via Docker).

All paths are valid for evaluating the same core application logic.

---

## Why Three Paths?

To reduce setup friction during evaluation, we **highly recommend Path 1**. It requires no backend configuration on your end, bypasses potential Docker/network issues, and gives you immediate visual access to the system. 

If device-level verification is needed, Path 2 runs on a real phone seamlessly.

If you specifically want to review the Docker containers and backend initialization on your own machine, Path 3 provisions the entire infrastructure locally.

---

## Path 1: Fastest Verification (Web Frontend -> Live Dev Server)

Use this path to skip backend setup and connect the web app directly to our hosted dev server.

### Steps

1. Open terminal in project root.
2. Run:

```bash
cd cams-react-native
npm install
npm run web
```

*(By default, the frontend app is configured to point directly to our live dev server unless overridden).*

3. Open the local address provided in the terminal (usually `http://localhost:8081`).

---

## Path 2: Android Device Check with Expo Go

Use this path if you want to validate the app on a physical Android device.

### Why Path 2 Uses the Live Dev Backend
Connecting a physical Android device to a laptop-hosted local backend can be fragile (firewall/port exposure, tunnel instability). By using the live backend, we ensure:
- stable connectivity on real devices
- zero local network reconfiguration required on your end

### Steps
1. Install the "Expo Go" app on your Android phone.
2. In terminal:

```bash
cd cams-react-native
npm install
npm start -- --tunnel
```

3. Scan the QR code shown in the terminal with Expo Go.

---

## Demo Credentials For Path 1, 2

Use the following dummy credentials to explore the different roles. 
*(Note: These credentials are pre-configured and will **only work on the hosted dev server**, meaning they apply directly to Path 1 and Path 2.)*

- **Admin**
  - Email: `202353080001@nuist.edu.cn`
  - Password: `password123`
- **President**
  - Email: `202353080002@nuist.edu.cn`
  - Password: `password123`
- **Student**
  - Email: `202353080100@nuist.edu.cn`
  - Password: `password123`

---

## Path 3: Full Local Stack (For Deep Technical Evaluation)

Use this path if you specifically want to run the entire backend infrastructure (API, Postgres, Redis, Celery workers) locally on your machine.

### Requirements
Use these exact verified versions for predictable results:
- Docker Engine: 29.3.1+
- Docker Compose: v5.0.2+
- Node.js: v24.14.1+
- npm: 11.11.0+

### Steps

1. Open terminal in project root.
2. Run:

```bash
./start-local.sh
```

*(This script automatically uses Docker Compose to build and start the backend components. Once healthy, it launches the web app locally).*

3. Open:
- Frontend: `http://localhost:19006`
- API Docs: `http://localhost:8000/docs`

4. When finished, stop everything:

```bash
./stop-local.sh
```

---

## If Something Fails

We generally recommend sticking to **Path 1** for the most reliable and frictionless experience. 

If you are attempting Path 3 (Full Stack) and encounter issues:
- Try a local reset to clear stale volumes:
  ```bash
  ./stop-local.sh --volumes
  ./start-local.sh
  ```
