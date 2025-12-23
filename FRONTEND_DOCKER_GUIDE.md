# Dockerization Guide for Flutter Web Frontend

This guide outlines the steps required to containerize the Flutter Web application. This is necessary to deploy the frontend alongside the existing Python backend on our Azure Virtual Machine.

**Goal:** Create a lightweight Docker container that serves the Flutter app using Nginx and proxies API calls to the backend.

---

## 1. Create `nginx.conf`
Create a file named `nginx.conf` in the root of your project directory. This configuration ensures that:
1.  The Flutter app loads correctly (SPA routing).
2.  API requests (starting with `/api`) are forwarded to the backend container automatically.

```nginx
events {
    worker_connections 1024;
}

http {
    include       /etc/nginx/mime.types;
    default_type  application/octet-stream;

    server {
        listen 80;
        server_name localhost;

        root /usr/share/nginx/html;
        index index.html index.htm;

        # 1. Serve the Flutter Web App
        # This directive ensures that if a user refreshes the page on a deep link 
        # (e.g., /dashboard), Nginx serves index.html instead of 404ing, 
        # allowing Flutter to handle the routing.
        location / {
            try_files $uri $uri/ /index.html;
        }

        # 2. Proxy API requests to the Backend
        # This forwards any request starting with /api to the backend service.
        # "backend" is the service name we will define in docker-compose.
        location /api/ {
            proxy_pass http://backend:8000;
            proxy_set_header Host $host;
            proxy_set_header X-Real-IP $remote_addr;
            proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        }
    }
}
```

---

## 2. Create `.dockerignore`
Create a file named `.dockerignore` to prevent unnecessary files from slowing down the build context.

```text
.git
.github
.idea
.vscode
build
.dart_tool
test
ios
android
linux
macos
windows
```

---

## 3. Create `Dockerfile`
Create a file named `Dockerfile` (no extension) in the root. We will use a **Multi-Stage Build** to keep the final image size very small (usually under 20MB).

```dockerfile
# Stage 1: Build the Flutter Web App
FROM ghcr.io/cirruslabs/flutter:stable AS build

WORKDIR /app

# Copy dependency definitions
COPY pubspec.yaml pubspec.lock ./

# Get dependencies
RUN flutter pub get

# Copy the rest of the code
COPY . .

# Build for web
# --release: Optimize for production
# --web-renderer html: Optional, ensures compatibility. Remove if 'canvaskit' is preferred.
RUN flutter build web --release

# Stage 2: Serve with Nginx
FROM nginx:alpine

# Copy the build artifacts from the previous stage
COPY --from=build /app/build/web /usr/share/nginx/html

# Copy our custom Nginx config
COPY nginx.conf /etc/nginx/nginx.conf

# Expose port 80
EXPOSE 80

# Start Nginx
CMD ["nginx", "-g", "daemon off;"]
```

---

## 4. Local Verification (How to Test)

Before pushing, please verify the build works locally.

1.  **Build the image:**
    ```bash
    docker build -t flutter-frontend .
    ```

2.  **Run the container:**
    ```bash
    docker run -p 8080:80 flutter-frontend
    ```

3.  **Check the browser:**
    Open [http://localhost:8080](http://localhost:8080). You should see the application running.
    *(Note: API calls will fail locally unless you are also running the backend container in the same network, but the UI should load).*

---

## Summary for Deployment Team
Once these files (`Dockerfile`, `nginx.conf`, `.dockerignore`) are committed and pushed to the repository, the DevOps team will:
1.  Clone this repo on the Azure VM.
2.  Update the `docker-compose.yml` to include this frontend service.
3.  Map the Nginx proxy to the running backend service.
