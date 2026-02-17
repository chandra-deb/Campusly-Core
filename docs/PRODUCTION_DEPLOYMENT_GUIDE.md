# Production Deployment Guide
## Caddy + Docker + Flutter + FastAPI

This guide explains how the entire production deployment is configured for the CAMS (Campus Activity Management System).

---

## 📋 Table of Contents

1. [Architecture Overview](#architecture-overview)
2. [Why This Stack?](#why-this-stack)
3. [Docker Compose Setup](#docker-compose-setup)
4. [Caddy Configuration](#caddy-configuration)
5. [Frontend Build Process](#frontend-build-process)
6. [SSL/HTTPS Setup](#sslhttps-setup)
7. [Deployment Steps](#deployment-steps)
8. [Troubleshooting](#troubleshooting)
9. [Maintenance](#maintenance)

---

## 🏗 Architecture Overview

### System Components

```
Internet (HTTPS)
    ↓
Caddy (Reverse Proxy + SSL)
    ├─→ /api/* → FastAPI Backend (port 8000)
    └─→ /* → Flutter Web App (static files)
```

### Services Running

| Service | Purpose | Port (Internal) |
|---------|---------|-----------------|
| **backend** | FastAPI application | 8000 |
| **worker** | Background jobs (ARQ) | N/A |
| **db** | PostgreSQL database | 5432 |
| **redis** | Cache + job queue | 6379 |
| **frontend** | Builds Flutter web app | N/A (volume only) |
| **caddy** | HTTPS + reverse proxy | 80, 443 |

---

## 🤔 Why This Stack?

### Why Caddy?

**Caddy's Superpowers:**
1. **Automatic HTTPS** - Gets SSL certificates from Let's Encrypt automatically
2. **Auto-renewal** - Certificates renew themselves, zero maintenance
3. **Simple config** - One file, easy to read
4. **HTTP/2 & HTTP/3** - Modern protocols enabled by default
5. **Zero downtime reloads** - Update config without stopping

**Alternatives we didn't use:**
- **Nginx + Certbot**: Requires manual SSL setup, cron jobs for renewal
- **Traefik**: More complex, better for multi-domain setups
- **Just nginx**: No automatic SSL

### Why Docker Compose?

1. **Single command deployment** - `dcprod up -d --build`
2. **Isolated environments** - Each service in its own container
3. **Easy rollback** - If something breaks, just roll back
4. **Consistent across environments** - Same setup dev → prod
5. **Network isolation** - Services communicate via internal network

---

## 🐳 Docker Compose Setup

### File Structure

```
CAMS-Backend/
├── docker-compose.yml          # Base configuration (all environments)
├── docker-compose.prod.yml     # Production overrides
├── Caddyfile                   # Caddy reverse proxy config
└── .env                        # Environment variables

camps_app/                      # Flutter frontend (separate repo)
├── Dockerfile                  # Multi-stage build
└── lib/                        # Flutter source code
```

### Docker Compose Files Explained

#### `docker-compose.yml` (Base)

Contains services common to all environments:
```yaml
services:
  backend:
    build: .
    networks:
      - cams_network
    depends_on:
      - db
      - redis
```

#### `docker-compose.prod.yml` (Production Overrides)

Adds production-specific configurations:

**1. Backend Service**
```yaml
backend:
  build: .
  restart: always  # Auto-restart if crashes
  logging:
    driver: "json-file"
    options:
      max-size: "10m"  # Rotate logs
      max-file: "3"    # Keep last 3 files
```

**2. Frontend Service (Flutter Builder)**
```yaml
frontend:
  build:
    context: ../camps_app        # Flutter app location
    dockerfile: Dockerfile
    target: build                # Stop at build stage (skip nginx)
    args:
      - API_BASE_URL=/api       # Configure API endpoint
  restart: always
  volumes:
    - flutter_build:/app/build/web  # Share build output
```

**What happens here:**
- Docker builds Flutter web app inside container
- Uses `target: build` to stop at first stage (before nginx layer)
- Build output stored in named volume `flutter_build`
- Volume shared with Caddy to serve static files

**3. Caddy Service**
```yaml
caddy:
  image: caddy:2
  restart: always
  depends_on:
    - backend
    - frontend              # Wait for Flutter build
  environment:
    - PUBLIC_DOMAIN=${PUBLIC_DOMAIN}  # From .env file
    - ACME_EMAIL=${ACME_EMAIL}        # For Let's Encrypt
  ports:
    - "80:80"              # HTTP (redirects to HTTPS)
    - "443:443"            # HTTPS
    - "443:443/udp"        # HTTP/3 (QUIC)
  volumes:
    - ./Caddyfile:/etc/caddy/Caddyfile:ro      # Config (read-only)
    - flutter_build:/srv/flutter:ro            # Flutter files (read-only)
    - caddy_data:/data                         # SSL certificates
    - caddy_config:/config                     # Caddy internal config
```

**Volume Breakdown:**
- `./Caddyfile` → Caddy reads our reverse proxy rules
- `flutter_build` → Contains Flutter web files from frontend container
- `caddy_data` → Stores SSL certificates (persists across restarts)
- `caddy_config` → Caddy's internal state

---

## 🌐 Caddy Configuration

### Caddyfile Explained

```caddyfile
{$PUBLIC_DOMAIN} {
  # Using domain from environment variable
  # Example: nuistcams.me
  
  encode gzip
  # Compress responses to reduce bandwidth
  
  # Hide API documentation from public
  handle /api/docs* {
    respond 404
  }
  handle /api/redoc* {
    respond 404
  }
  handle /api/openapi.json {
    respond 404
  }
  
  # API routes → FastAPI backend
  handle /api/* {
    reverse_proxy backend:8000
    # Routes to backend container on internal network
    # "backend" is the service name from docker-compose
  }
  
  # Everything else → Flutter web app
  handle {
    root * /srv/flutter
    # Serve files from volume mounted at /srv/flutter
    
    try_files {path} /index.html
    # For SPA routing: if file doesn't exist, serve index.html
    # This lets Flutter handle routes like /dashboard, /activities, etc.
    
    file_server
    # Enable static file serving
  }
}
```

### How SSL Works (Automatic)

**First Deployment Flow:**
1. Caddy starts and reads domain from `{$PUBLIC_DOMAIN}`
2. Detects it's not `localhost` or `http://`
3. Contacts Let's Encrypt ACME servers
4. Performs HTTP-01 challenge (verifies domain ownership)
5. Gets SSL certificate (usually takes 10-30 seconds)
6. Saves certificate to `/data/caddy/` (persisted in volume)
7. Automatically redirects HTTP → HTTPS

**Subsequent Startups:**
- Certificate already exists in volume
- Caddy loads it immediately
- No delay, instant HTTPS

**Certificate Renewal:**
- Caddy checks certificates daily
- Auto-renews when < 30 days remaining
- Zero downtime during renewal
- No cron jobs needed

---

## 🎨 Frontend Build Process

### Flutter Dockerfile (Multi-Stage)

```dockerfile
# Stage 1: Build the Flutter Web App
FROM ghcr.io/cirruslabs/flutter:3.38.1 AS build

WORKDIR /app

# Build arg for API base URL
ARG API_BASE_URL=/api

# Copy dependency definitions
COPY pubspec.yaml ./

# Get dependencies
RUN flutter pub get

# Copy the rest of the code
COPY . .

# Build for web with API_BASE_URL
RUN flutter build web --release --dart-define=API_BASE_URL=${API_BASE_URL}

# Keep container alive so volume stays accessible
CMD ["tail", "-f", "/dev/null"]

# Stage 2: Serve with Nginx (NOT USED - we skip this)
FROM nginx:alpine
# ... This stage is skipped by using target: build
```

### Build Process Explained

**Step 1: Docker Build**
```bash
docker build \
  --target build \               # Stop at first stage
  --build-arg API_BASE_URL=/api \ # Pass API base URL
  ../camps_app
```

**Step 2: Flutter Build**
- Runs inside container
- Configures API base URL via `--dart-define`
- Outputs static files to `/app/build/web/`
- Contains: HTML, JS, CSS, assets

**Step 3: Volume Sharing**
```yaml
volumes:
  - flutter_build:/app/build/web
```
- Build output stored in Docker volume
- Volume mounted to Caddy at `/srv/flutter`
- Caddy serves files directly

**Why This Approach?**
- ✅ No need for Flutter on host machine
- ✅ Reproducible builds (same environment every time)
- ✅ Build once, use forever (until code changes)
- ✅ Caddy reads from same volume

---

## 🔒 SSL/HTTPS Setup

### Domain Configuration

**DNS Requirements:**
- A record pointing to your server IP
- Example:
  ```
  Type: A
  Host: @
  Value: 52.184.81.146
  TTL: Automatic
  ```

**Environment Variables (`.env`):**
```bash
PUBLIC_DOMAIN=nuistcams.me
ACME_EMAIL=mail.chandradeb@gmail.com
```

### Let's Encrypt Integration

**How Caddy Gets Certificates:**

1. **ACME Challenge (HTTP-01)**
   ```
   Let's Encrypt: "Prove you own nuistcams.me"
   Caddy: "I'll put a file at http://nuistcams.me/.well-known/acme-challenge/TOKEN"
   Let's Encrypt: *checks file* "OK, certificate issued"
   ```

2. **Certificate Storage**
   ```
   /data/caddy/certificates/
   └── acme-v02.api.letsencrypt.org-directory/
       └── nuistcams.me/
           ├── nuistcams.me.crt  # Public certificate
           └── nuistcams.me.key  # Private key
   ```

3. **Auto-Renewal (Every 30 days)**
   - Caddy checks daily
   - Renews when < 30 days left
   - Uses HTTPS-ALPN-01 challenge (no downtime)

### Security Features (Auto-Enabled)

- ✅ TLS 1.2 and 1.3 only
- ✅ Strong cipher suites
- ✅ HTTP/2 enabled
- ✅ HSTS headers
- ✅ Automatic HTTP → HTTPS redirect
- ✅ OCSP stapling

---

## 🚀 Deployment Steps

### Initial Setup

**1. Clone Both Repositories**
```bash
cd /home/chandra/DEV
git clone https://github.com/your-org/CAMS-Backend.git
git clone -b finilizing-mvp https://github.com/chandra-deb/camps_app.git
```

**2. Configure Environment**
```bash
cd CAMS-Backend
cp .env.example .env  # If exists
nano .env
```

Update these values:
```bash
# Database
POSTGRES_USER=your_user
POSTGRES_PASSWORD=strong_password
POSTGRES_DB=camps_db

# Security
SECRET_KEY=generate_random_secret_here
ACCESS_TOKEN_EXPIRE_MINUTES=15
REFRESH_TOKEN_EXPIRE_DAYS=7

# Domain
PUBLIC_DOMAIN=nuistcams.me
ACME_EMAIL=your-email@example.com
ALLOWED_ORIGINS=https://nuistcams.me

# Admin
ADMIN_EMAIL=admin@university.edu
ADMIN_PASSWORD=secure_password
ADMIN_NAME="System Administrator"
```

**3. Configure DNS**
- Add A record in Namecheap:
  - Type: A
  - Host: @
  - Value: Your server IP
  - TTL: Automatic

**4. Deploy**
```bash
# Create alias (if not exists)
echo 'alias dcprod="docker compose -f docker-compose.yml -f docker-compose.prod.yml"' >> ~/.bashrc
source ~/.bashrc

# Deploy all services
dcprod down               # Stop any existing containers
dcprod up -d --build      # Build and start everything
```

### Deployment Process Explained

**What `dcprod up -d --build` does:**

1. **Builds Backend Image**
   - Installs Python dependencies
   - Copies application code
   - Creates container

2. **Builds Frontend Image**
   - Installs Flutter dependencies
   - Builds web app with `/api` as base URL
   - Outputs to volume
   - Stops at `build` stage (skips nginx)

3. **Starts Database (PostgreSQL)**
   - Creates volume for data persistence
   - Exposes port 5432 (internal only)

4. **Starts Redis**
   - For caching and job queue
   - Exposes port 6379 (internal only)

5. **Starts Backend**
   - Runs FastAPI application
   - Connects to DB and Redis
   - Creates initial admin user (if not exists)

6. **Starts Worker**
   - Background job processor
   - Processes queued tasks

7. **Starts Caddy**
   - Reads Caddyfile
   - Gets SSL certificate (first time)
   - Routes traffic to backend/frontend

**Network Flow:**
```
┌─────────────────────────────────────────┐
│  Docker Network: cams_network           │
│                                         │
│  backend:8000 ←──────────┐             │
│                           │             │
│  db:5432                  │             │
│                           │             │
│  redis:6379               │             │
│                           │             │
│  frontend:80 ─────→ volume             │
│                           │             │
│  caddy:80,443 ────────────┘             │
└─────────────┬───────────────────────────┘
              │
        Internet (ports 80, 443)
```

---

## 🔍 Monitoring & Logs

### View Logs

```bash
# All services
dcprod logs -f

# Specific service
dcprod logs -f backend
dcprod logs -f caddy
dcprod logs -f frontend

# Last 100 lines
dcprod logs --tail=100 backend
```

### Check Service Status

```bash
# List running containers
dcprod ps

# Expected output:
# NAME                    STATUS
# cams-backend-backend-1  Up 5 minutes
# cams-backend-worker-1   Up 5 minutes
# cams-backend-db-1       Up 5 minutes
# cams-backend-redis-1    Up 5 minutes
# cams-backend-frontend-1 Up 5 minutes
# cams-backend-caddy-1    Up 5 minutes
```

### Health Checks

```bash
# Backend health
curl https://nuistcams.me/api/health

# Frontend
curl https://nuistcams.me/

# Check SSL certificate
curl -vI https://nuistcams.me 2>&1 | grep -i "SSL certificate"
```

---

## 🐛 Troubleshooting

### Issue 1: Caddy Can't Get SSL Certificate

**Symptoms:**
```
caddy: certificate request failed
```

**Causes & Solutions:**

1. **DNS not propagated yet**
   ```bash
   # Check DNS resolution
   nslookup nuistcams.me
   
   # Wait 10-30 minutes, then restart
   dcprod restart caddy
   ```

2. **Port 80 blocked**
   ```bash
   # Check firewall
   sudo ufw status
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   ```

3. **Domain not pointing to server**
   ```bash
   # Check what IP domain resolves to
   dig nuistcams.me +short
   
   # Should match your server IP
   curl ifconfig.me
   ```

### Issue 2: 404 on Frontend

**Symptoms:**
- API works: `https://nuistcams.me/api/health` ✅
- Frontend doesn't: `https://nuistcams.me/` ❌

**Solution:**
```bash
# Check if Flutter build exists
dcprod exec caddy ls -la /srv/flutter

# If empty, rebuild frontend
dcprod up -d --build frontend
dcprod restart caddy
```

### Issue 3: API Calls Fail from Frontend

**Symptoms:**
- Frontend loads
- Login/API calls fail with CORS errors

**Solution:**
```bash
# Check ALLOWED_ORIGINS in .env
cat .env | grep ALLOWED_ORIGINS

# Should be:
ALLOWED_ORIGINS=https://nuistcams.me

# Update and restart
nano .env
dcprod restart backend
```

### Issue 4: Frontend Shows Wrong API URL

**Symptoms:**
- Frontend makes calls to `http://localhost:8000/api` instead of `/api`

**Solution:**
```bash
# Rebuild frontend with correct API_BASE_URL
dcprod stop frontend
dcprod rm frontend
dcprod up -d --build frontend
dcprod restart caddy
```

### Issue 5: Container Keeps Restarting

**Check logs:**
```bash
dcprod logs backend
```

**Common causes:**
- Database connection failed
- Missing environment variables
- Port already in use

**Solution:**
```bash
# Check if all required services are up
dcprod ps

# Restart in order
dcprod restart db
dcprod restart redis
dcprod restart backend
```

---

## 🔧 Maintenance

### Update Backend Code

```bash
cd CAMS-Backend
git pull origin main
dcprod up -d --build backend worker
```

### Update Frontend Code

```bash
cd ../camps_app
git pull origin finilizing-mvp

cd ../CAMS-Backend
dcprod up -d --build frontend
dcprod restart caddy
```

### Database Migrations

```bash
# Create migration
dcprod exec backend alembic revision --autogenerate -m "Description"

# Apply migrations
dcprod exec backend alembic upgrade head
```

### Backup Database

```bash
# Backup
dcprod exec db pg_dump -U chandra camps_db > backup_$(date +%Y%m%d).sql

# Restore
cat backup_20260216.sql | dcprod exec -T db psql -U chandra camps_db
```

### View SSL Certificate Info

```bash
dcprod exec caddy caddy list-certificates
```

### Update Caddy Configuration

```bash
nano Caddyfile
dcprod exec caddy caddy reload --config /etc/caddy/Caddyfile
# No downtime!
```

### Clean Up Old Builds

```bash
# Remove unused images
docker image prune -a

# Remove unused volumes (CAREFUL!)
docker volume prune
```

---

## 📊 Performance Tuning

### Frontend Optimization

**Caddyfile additions:**
```caddyfile
{$PUBLIC_DOMAIN} {
  encode gzip zstd  # Better compression
  
  @static {
    path *.js *.css *.png *.jpg *.woff2
  }
  header @static Cache-Control "public, max-age=31536000, immutable"
  
  # ... rest of config
}
```

### Backend Optimization

**docker-compose.prod.yml additions:**
```yaml
backend:
  deploy:
    resources:
      limits:
        cpus: '2'
        memory: 2G
      reservations:
        cpus: '0.5'
        memory: 512M
```

---

## 🎓 Learning Notes

### Key Concepts You Should Understand

**1. Reverse Proxy**
- Client thinks it's talking to one server
- Proxy forwards requests to multiple backend servers
- Benefits: Load balancing, SSL termination, caching

**2. Docker Volumes**
- Persistent storage for containers
- Survives container restarts
- Can be shared between containers
- Named volumes managed by Docker

**3. Multi-Stage Docker Builds**
- Build in one image, run in another
- Smaller final image size
- Separate build dependencies from runtime

**4. Docker Compose Overrides**
- Base config + environment-specific overrides
- `docker-compose.yml` + `docker-compose.prod.yml`
- Merge happens automatically with `-f` flag

**5. Let's Encrypt ACME**
- Automated certificate authority
- Free SSL certificates
- Automatic renewal
- Industry standard

---

## 📚 Additional Resources

**Caddy Documentation:**
- https://caddyserver.com/docs/
- https://caddyserver.com/docs/caddyfile

**Docker Compose:**
- https://docs.docker.com/compose/

**Let's Encrypt:**
- https://letsencrypt.org/how-it-works/

**Flutter Web Deployment:**
- https://docs.flutter.dev/deployment/web

---

## ✅ Checklist: Before Going Live

- [ ] DNS A record configured
- [ ] `.env` file populated with secure values
- [ ] Database password changed from default
- [ ] SECRET_KEY is random and secure (>32 characters)
- [ ] ADMIN_PASSWORD is strong
- [ ] Firewall allows ports 80, 443
- [ ] All services start successfully
- [ ] SSL certificate obtained
- [ ] Frontend loads at root URL
- [ ] API responds at `/api/health`
- [ ] Login works
- [ ] Database backups configured
- [ ] Monitoring/alerting setup (optional)

---

## 🤝 Support

If you encounter issues:
1. Check logs: `dcprod logs -f`
2. Review this guide's Troubleshooting section
3. Check Docker/Caddy documentation
4. Ask in team chat with specific error messages

---

**Last Updated:** February 16, 2026  
**Version:** 1.0  
**Maintainer:** Chandra Deb
