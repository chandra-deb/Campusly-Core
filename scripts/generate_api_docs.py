"""
API Documentation Generator Script

This script analyzes FastAPI endpoints and generates comprehensive OpenAPI
specification YAML files with auth/authorization details for frontend developers.

Usage:
    python scripts/generate_api_docs.py [--output docs/api/openapi.yaml]
    python scripts/generate_api_docs.py --module activities
    python scripts/generate_api_docs.py --all
"""
import argparse
import asyncio
import yaml
from pathlib import Path
from typing import Any
from datetime import datetime

# Add project root to path
import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

from main import app


def get_auth_info_from_dependencies(endpoint_func) -> dict[str, Any]:
    """
    Analyze endpoint function dependencies to determine auth requirements.
    
    Returns:
        dict with keys:
        - auth_method: "basic" | "bearer" | "none"
        - required_role: "admin" | "student" | "president" | "any"
        - ownership_check: Description of ownership verification if any
    """
    auth_info = {
        "auth_method": "basic",  # Default for CAMS
        "required_role": "any",
        "ownership_check": None,
        "permission_description": "Any authenticated user"
    }
    
    # Get function annotations
    annotations = getattr(endpoint_func, "__annotations__", {})
    
    for param_name, param_type in annotations.items():
        type_str = str(param_type)
        
        # Check for admin requirement
        if "require_admin" in type_str:
            auth_info["required_role"] = "admin"
            auth_info["permission_description"] = "Admin only"
        
        # Check for student requirement
        elif "require_student" in type_str or "get_student_profile" in type_str:
            auth_info["required_role"] = "student"
            auth_info["permission_description"] = "Student only"
        
        # Check for president/activity verifier
        elif "ActivityPermissionVerifier" in type_str:
            auth_info["required_role"] = "president_or_admin"
            auth_info["ownership_check"] = "Must be President of the organization or Admin"
            auth_info["permission_description"] = "President or Admin"
        
        # Check for org ownership
        elif "get_org_for_admin" in type_str:
            auth_info["required_role"] = "admin"
            auth_info["ownership_check"] = "Admin must own the organization"
            auth_info["permission_description"] = "Admin (organization owner)"
        
        # Check for general auth
        elif "get_current_user" in type_str:
            auth_info["required_role"] = "any"
            auth_info["permission_description"] = "Any authenticated user"
    
    return auth_info


def extract_docstring_permission(docstring: str | None) -> str | None:
    """Extract permission info from docstring if present."""
    if not docstring:
        return None
    
    for line in docstring.split('\n'):
        line = line.strip()
        if line.startswith("**Permission**:"):
            return line.replace("**Permission**:", "").strip()
    
    return None


def generate_error_responses() -> dict[str, Any]:
    """Generate standard error response schemas."""
    return {
        "400": {
            "description": "Validation Error - Invalid request data",
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/ErrorResponse"},
                    "example": {"detail": "Invalid field value"}
                }
            }
        },
        "401": {
            "description": "Unauthorized - Authentication required",
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/ErrorResponse"},
                    "example": {"detail": "Not authenticated"}
                }
            }
        },
        "403": {
            "description": "Forbidden - Insufficient permissions",
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/ErrorResponse"},
                    "example": {"detail": "Admin access required"}
                }
            }
        },
        "404": {
            "description": "Not Found - Resource does not exist",
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/ErrorResponse"},
                    "example": {"detail": "Resource not found"}
                }
            }
        },
        "409": {
            "description": "Conflict - Resource already exists",
            "content": {
                "application/json": {
                    "schema": {"$ref": "#/components/schemas/ErrorResponse"},
                    "example": {"detail": "Resource already exists"}
                }
            }
        }
    }


def enhance_openapi_with_auth(openapi_schema: dict) -> dict:
    """
    Enhance the OpenAPI schema with detailed auth information.
    
    Args:
        openapi_schema: The base OpenAPI schema from FastAPI
    
    Returns:
        Enhanced OpenAPI schema with auth details
    """
    # Update info section
    openapi_schema["info"]["description"] = """
# Campus Activity Management System API

## Overview
This API provides endpoints for managing university student activities, organizations, attendance tracking, and stamp/certificate issuance.

## Authentication
All endpoints require **HTTP Basic Authentication** unless otherwise noted.

**Format**: `Authorization: Basic base64(username:password)`

### How to Authenticate
1. Encode `username:password` in Base64
2. Add header: `Authorization: Basic <encoded_credentials>`

**Example (curl)**:
```bash
curl -u "username:password" https://api.cams.university.edu/api/activities
```

**Example (JavaScript/Flutter)**:
```dart
import 'dart:convert';
final credentials = base64Encode(utf8.encode('$username:$password'));
headers['Authorization'] = 'Basic $credentials';
```

## Authorization Roles
| Role | Description | Access Level |
|------|-------------|--------------|
| **ADMIN** | University administrators | Full system access, org management |
| **STUDENT** | Regular students | View activities, register, scan QR |
| **PRESIDENT** | Students with org leadership | Create/manage org activities |

## Common Response Codes
| Code | Description |
|------|-------------|
| 200 | Success |
| 201 | Created |
| 400 | Validation error |
| 401 | Authentication required |
| 403 | Insufficient permissions |
| 404 | Resource not found |
| 409 | Conflict (duplicate) |

## Date/Time Format
- All datetime: ISO 8601 (`YYYY-MM-DDTHH:mm:ss`)
- All dates: `YYYY-MM-DD`
- Timezone: UTC

## Pagination
Use query parameters:
- `skip`: Number of records to skip (default: 0)
- `limit`: Max records to return (default: 20, max: 100)
"""

    # Ensure security schemes are defined
    if "components" not in openapi_schema:
        openapi_schema["components"] = {}
    
    openapi_schema["components"]["securitySchemes"] = {
        "bearerAuth": {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "JWT",
            "description": "JWT Bearer Token. Obtain via /auth/login endpoint."
        }
    }
    
    # Add error response schema
    if "schemas" not in openapi_schema["components"]:
        openapi_schema["components"]["schemas"] = {}
    
    openapi_schema["components"]["schemas"]["ErrorResponse"] = {
        "type": "object",
        "properties": {
            "detail": {
                "type": "string",
                "description": "Error message"
            }
        },
        "required": ["detail"],
        "example": {
            "detail": "Resource not found"
        }
    }
    
    # Set default security (Bearer JWT)
    openapi_schema["security"] = [{"bearerAuth": []}]
    
    # Process each path to add auth info
    error_responses = generate_error_responses()
    
    for path, methods in openapi_schema.get("paths", {}).items():
        for method, details in methods.items():
            if method in ["get", "post", "put", "patch", "delete"]:
                # Add security to each endpoint (except public auth endpoints)
                if "security" not in details:
                    # Public endpoints like /auth/login and /auth/register don't need auth
                    if path not in ["/auth/login", "/auth/register", "/auth/register/admin"]:
                        details["security"] = [{"bearerAuth": []}]
                
                # Add common error responses
                if "responses" not in details:
                    details["responses"] = {}
                
                for code, response in error_responses.items():
                    if code not in details["responses"]:
                        details["responses"][code] = response
    
    return openapi_schema


def get_authorization_from_description(description: str) -> str:
    """Extract authorization info from endpoint description."""
    if not description:
        return "Any authenticated"
    
    desc_lower = description.lower()
    
    if "admin only" in desc_lower or "only admins" in desc_lower:
        return "🔴 Admin"
    elif "student only" in desc_lower or "only students" in desc_lower:
        return "🟢 Student"
    elif "president or admin" in desc_lower:
        return "🟡 President/Admin"
    elif "president" in desc_lower:
        return "🟡 President"
    elif "any authenticated" in desc_lower:
        return "🔵 Any"
    else:
        return "🔵 Any"


def generate_frontend_summary(openapi_schema: dict) -> str:
    """
    Generate a markdown summary table for frontend developers.
    """
    lines = [
        "# CAMS API Quick Reference",
        "",
        "> 📋 **For Frontend Developers**: This document provides a quick overview of all API endpoints.",
        "> Use the full `openapi.yaml` for complete schema details and code generation.",
        "",
        "## Authorization Legend",
        "| Icon | Meaning |",
        "|------|---------|",
        "| 🔴 | Admin only |",
        "| 🟡 | President or Admin |",
        "| 🟢 | Student only |",
        "| 🔵 | Any authenticated user |",
        "",
        "---",
        "",
        "## Endpoints by Module",
        ""
    ]
    
    # Group endpoints by tag
    endpoints_by_tag: dict[str, list] = {}
    
    for path, methods in openapi_schema.get("paths", {}).items():
        for method, details in methods.items():
            if method in ["get", "post", "put", "patch", "delete"]:
                tags = details.get("tags", ["Other"])
                tag = tags[0] if tags else "Other"
                
                if tag not in endpoints_by_tag:
                    endpoints_by_tag[tag] = []
                
                description = details.get("description", "")
                summary = details.get("summary", "No description")
                auth_level = get_authorization_from_description(description)
                
                endpoints_by_tag[tag].append({
                    "path": path,
                    "method": method.upper(),
                    "summary": summary,
                    "auth": auth_level
                })
    
    # Generate tables by tag
    for tag in sorted(endpoints_by_tag.keys()):
        endpoints = endpoints_by_tag[tag]
        lines.append(f"### {tag}")
        lines.append("")
        lines.append("| Method | Endpoint | Auth | Description |")
        lines.append("|--------|----------|------|-------------|")
        
        for ep in endpoints:
            lines.append(f"| `{ep['method']}` | `{ep['path']}` | {ep['auth']} | {ep['summary']} |")
        
        lines.append("")
    
    lines.extend([
        "",
        "## Enum Values",
        "",
        "### ActivityStatus",
        "- `DRAFT` - Activity is being configured",
        "- `PUBLISHED` - Activity is visible to students",
        "- `CANCELLED` - Activity was cancelled",
        "- `COMPLETED` - Activity has ended",
        "",
        "### ActivityType",
        "- `SEMINAR` - Educational seminar",
        "- `WORKSHOP` - Hands-on workshop",
        "- `COMPETITION` - Competitive event",
        "- `VOLUNTEER` - Volunteer activity",
        "- `MEETING` - Organization meeting",
        "- `OTHER` - Other activity type",
        "",
        "### UserType",
        "- `STUDENT` - Regular student",
        "- `ADMIN` - University administrator",
        "",
        "### RegistrationStatus",
        "- `REGISTERED` - Successfully registered",
        "- `WAITLISTED` - On waitlist",
        "- `CANCELLED` - Registration cancelled by president",
        "- `WITHDRAWN` - Withdrawn by student",
        "",
        "### StampRuleType",
        "- `SESSION_RANGE` - Attend X sessions within a range",
        "- `ALL_SESSIONS` - Must attend all sessions",
        "- `PER_SESSION` - One stamp per session",
        "- `MANUAL` - President manually issues",
        "",
        "## Authentication Example (Dart/Flutter)",
        "",
        "```dart",
        "import 'dart:convert';",
        "import 'package:http/http.dart' as http;",
        "",
        "class ApiClient {",
        "  final String baseUrl;",
        "  String? _authHeader;",
        "",
        "  ApiClient({this.baseUrl = 'http://localhost:8000/api'});",
        "",
        "  void setCredentials(String username, String password) {",
        "    final credentials = base64Encode(utf8.encode('$username:$password'));",
        "    _authHeader = 'Basic $credentials';",
        "  }",
        "",
        "  Future<http.Response> get(String endpoint) async {",
        "    return http.get(",
        "      Uri.parse('$baseUrl$endpoint'),",
        "      headers: {'Authorization': _authHeader ?? ''},",
        "    );",
        "  }",
        "",
        "  Future<http.Response> post(String endpoint, Map<String, dynamic> body) async {",
        "    return http.post(",
        "      Uri.parse('$baseUrl$endpoint'),",
        "      headers: {",
        "        'Authorization': _authHeader ?? '',",
        "        'Content-Type': 'application/json',",
        "      },",
        "      body: jsonEncode(body),",
        "    );",
        "  }",
        "}",
        "```",
        "",
        f"*Generated on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*"
    ])
    
    return "\n".join(lines)


def export_openapi(output_path: Path, format: str = "yaml") -> None:
    """
    Export the enhanced OpenAPI specification.
    
    Args:
        output_path: Path to write the spec file
        format: Output format ('yaml' or 'json')
    """
    # Get the base OpenAPI schema from FastAPI
    openapi_schema = app.openapi()
    
    # Enhance with auth information
    enhanced_schema = enhance_openapi_with_auth(openapi_schema)
    
    # Create output directory if needed
    output_path.parent.mkdir(parents=True, exist_ok=True)
    
    # Write the spec
    if format == "yaml":
        with open(output_path, "w") as f:
            yaml.dump(enhanced_schema, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
    else:
        import json
        with open(output_path, "w") as f:
            json.dump(enhanced_schema, f, indent=2)
    
    print(f"✅ OpenAPI spec written to: {output_path}")
    
    # Also generate the summary markdown
    summary_path = output_path.parent / "API_QUICK_REFERENCE.md"
    summary = generate_frontend_summary(enhanced_schema)
    with open(summary_path, "w") as f:
        f.write(summary)
    
    print(f"✅ API summary written to: {summary_path}")


def main():
    parser = argparse.ArgumentParser(
        description="Generate OpenAPI specification with auth details"
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=Path("docs/api/openapi.yaml"),
        help="Output path for OpenAPI spec"
    )
    parser.add_argument(
        "--format",
        "-f",
        choices=["yaml", "json"],
        default="yaml",
        help="Output format"
    )
    
    args = parser.parse_args()
    export_openapi(args.output, args.format)


if __name__ == "__main__":
    main()
