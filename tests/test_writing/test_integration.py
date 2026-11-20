"""I1: route inventory and API mounting checks (no database access)."""
import re
from fastapi.routing import APIRoute

from app.main import app


EXPECTED = """
GET /writing/config
GET /me/writing-state
GET /me/writing-activities
POST /posts
PATCH /posts/{id}
POST /posts/{id}/publish
DELETE /posts/{id}
GET /posts
GET /posts/{id}
GET /me/posts
GET /me/posts/{id}
GET /students/{id}/writing-profile
GET /students/{id}/posts
GET /activities/{id}/posts
POST /posts/{id}/likes
DELETE /posts/{id}/likes
POST /posts/{id}/reads
GET /posts/{id}/comments
GET /posts/{id}/comments/{id}/replies
POST /posts/{id}/comments
DELETE /posts/{id}/comments/{id}
PUT /posts/{id}/comments/{id}/author-hide
DELETE /posts/{id}/comments/{id}/author-hide
GET /me/posts/{id}/hidden-comments
POST /collections
PATCH /collections/{id}
DELETE /collections/{id}
GET /me/collections
GET /students/{id}/collections
GET /collections/{id}
GET /collections/{id}/posts
PUT /collections/{id}/posts/{id}
DELETE /collections/{id}/posts/{id}
POST /posts/{id}/reports
POST /posts/{id}/comments/{id}/reports
GET /admin/writing/reports
GET /admin/writing/reports/{id}
POST /admin/writing/reports/{id}/resolve
GET /admin/writing/hidden-posts
GET /admin/posts/{id}
POST /admin/posts/{id}/hide
POST /admin/posts/{id}/restore
GET /admin/posts/{id}/comments/{id}
POST /admin/posts/{id}/comments/{id}/hide
POST /admin/posts/{id}/comments/{id}/restore
POST /admin/posts/{id}/reveal-author
GET /admin/writing/audit-log
"""


def normalized(path):
    return re.sub(r"\{[^}]+\}", "{id}", path)


def test_complete_writing_api_inventory_is_mounted_once():
    operations = []
    for route in app.routes:
        if hasattr(route, "methods"):
            operations.extend(f"{method} {normalized(route.path)}" for method in route.methods)
    for entry in EXPECTED.strip().splitlines():
        method, path = entry.split()
        operation = f"{method} /api{path}"
        assert operations.count(operation) == 1, operation


def test_writing_openapi_has_no_double_api_prefix():
    schema = app.openapi()
    assert not any(path.startswith('/api/api/') for path in schema['paths'])
    assert '/api/writing/config' in schema['paths']
    assert schema['paths']['/api/writing/config']['get']['security']


def test_every_writing_operation_is_authenticated_and_admin_routes_require_admin():
    from app.api.dependencies.auth import get_current_user, require_admin

    expected = {f'{method} /api{path}' for method, path in (entry.split() for entry in EXPECTED.strip().splitlines())}

    def calls(dependant):
        yield dependant.call
        for dependency in dependant.dependencies:
            yield from calls(dependency)

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        operations = {f'{method} {normalized(route.path)}' for method in route.methods}
        if not operations.intersection(expected):
            continue
        dependencies = set(calls(route.dependant))
        assert get_current_user in dependencies, route.path
        if route.path.startswith('/api/admin/'):
            assert require_admin in dependencies, route.path
