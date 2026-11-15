"""B3 contract tests: collection ownership, ordering and public visibility."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.core.config import settings


@pytest.fixture(autouse=True)
def writing_enabled(monkeypatch):
    monkeypatch.setattr(settings, 'WRITING_ENABLED', True)


def auth(token):
    return {'Authorization': f'Bearer {token}'}


async def seed_post(session, student_id, *, days=0, anonymous=False, status='PUBLISHED'):
    now = datetime.now(timezone.utc) - timedelta(days=days)
    result = await session.exec(text('''
        INSERT INTO posts (student_id,body,status,is_anonymous,published_at,published_date)
        VALUES (:student_id,:body,:status,:anonymous,:published_at,:published_date)
        RETURNING id
    '''), params=dict(student_id=student_id, body='A' * 500, status=status, anonymous=anonymous,
               published_at=now if status == 'PUBLISHED' else None,
               published_date=now.date() if status == 'PUBLISHED' else None))
    post_id = result.scalar_one()
    await session.commit()
    return post_id


async def create_collection(client, token, name='My reflections', **fields):
    response = await client.post('/api/collections', headers=auth(token), json={'name': name, **fields})
    assert response.status_code == 201, response.text
    return response.json()


async def test_collection_normalization_uniqueness_and_soft_delete(client, student_token, student_profile, db_session):
    collection = await create_collection(client, student_token, '  Cafe\u0301\t notes  ')
    assert collection['name'] == 'Café notes'
    assert collection['author']['student_id'] == student_profile.id
    assert collection['visible_post_count'] == 0
    duplicate = await client.post('/api/collections', headers=auth(student_token), json={'name': 'CAFÉ NOTES'})
    assert duplicate.status_code == 409
    assert duplicate.json()['details']['code'] == 'COLLECTION_NAME_EXISTS'
    for _ in range(2):
        response = await client.delete(f"/api/collections/{collection['id']}", headers=auth(student_token))
        assert response.status_code == 204
    assert (await client.get(f"/api/collections/{collection['id']}", headers=auth(student_token))).status_code == 404
    assert (await client.get('/api/me/collections', headers=auth(student_token))).json()['items'] == []
    reserved = await client.post('/api/collections', headers=auth(student_token), json={'name': 'café notes'})
    assert reserved.status_code == 409
    row = (await db_session.exec(text('SELECT deleted_at FROM collections WHERE id=:id'), params={'id': collection['id']})).one()
    assert row.deleted_at is not None


async def test_collection_patch_uses_partial_updates_and_rejects_unknown_fields(client, student_token):
    collection = await create_collection(client, student_token, description='Original')
    path = f"/api/collections/{collection['id']}"
    updated = await client.patch(path, headers=auth(student_token), json={'name': 'Renamed'})
    assert updated.status_code == 200
    assert updated.json()['description'] == 'Original'
    for payload in ({'student_id': 123}, {'name': None}, {'description': None}):
        response = await client.patch(path, headers=auth(student_token), json=payload)
        assert response.status_code == 422


@pytest.mark.parametrize('payload,code', [
    ({'name': ' \t '}, 'TEXT_TOO_SHORT'),
    ({'name': 'x' * 81}, 'TEXT_TOO_LONG'),
    ({'name': 'Safe\u0000name'}, 'INVALID_TEXT'),
    ({'name': 'Safe', 'description': 'x' * 501}, 'TEXT_TOO_LONG'),
])
async def test_collection_text_bounds_reject_without_creating_rows(client, student_token, db_session, payload, code):
    before = (await db_session.exec(text('SELECT count(*) FROM collections'))).scalar_one()
    result = await client.post('/api/collections', headers=auth(student_token), json=payload)
    assert result.status_code == 400
    assert result.json()['details']['code'] == code
    assert (await db_session.exec(text('SELECT count(*) FROM collections'))).scalar_one() == before


async def test_admin_can_read_but_cannot_manage_collections(client, student_token, admin_token, db_session):
    collection = await create_collection(client, student_token)
    response = await client.get(f"/api/collections/{collection['id']}", headers=auth(admin_token))
    assert response.status_code == 200
    for method, path, payload in (
        ('post', '/api/collections', {'name': 'Admin collection'}),
        ('patch', f"/api/collections/{collection['id']}", {'name': 'Stolen'}),
    ):
        assert (await client.request(method, path, headers=auth(admin_token), json=payload)).status_code == 403
    assert (await client.delete(f"/api/collections/{collection['id']}", headers=auth(admin_token))).status_code == 403
    assert (await db_session.exec(text('SELECT name FROM collections WHERE id=:id'), params={'id': collection['id']})).scalar_one() == collection['name']


async def test_membership_position_null_group_and_visibility(client, student_token, student_profile, db_session):
    collection = await create_collection(client, student_token)
    posts = [await seed_post(db_session, student_profile.id, days=day) for day in range(4)]
    base = f"/api/collections/{collection['id']}/posts"
    for post_id, position in zip(posts, [None, 2, 2, 0]):
        result = await client.put(f'{base}/{post_id}', headers=auth(student_token), json={'position': position})
        assert result.status_code == 200, result.text
    ids = []
    cursor = None
    while True:
        params = {'limit': 1, **({'cursor': cursor} if cursor else {})}
        page = (await client.get(base, params=params, headers=auth(student_token))).json()
        ids.extend(item['id'] for item in page['items'])
        if not page['has_more']:
            assert page['next_cursor'] is None
            break
        assert page['next_cursor'] is not None
        cursor = page['next_cursor']
    assert ids == [posts[3], posts[1], posts[2], posts[0]]
    await db_session.exec(text('UPDATE posts SET deleted_at=CURRENT_TIMESTAMP WHERE id=:id'), params={'id': posts[1]})
    await db_session.commit()
    page = (await client.get(base, headers=auth(student_token))).json()
    assert [item['id'] for item in page['items']] == [posts[3], posts[2], posts[0]]
    detail = (await client.get(f"/api/collections/{collection['id']}", headers=auth(student_token))).json()
    assert detail['visible_post_count'] == 3
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 4


async def test_membership_eligibility_idempotence_and_validation(client, student_token, student_profile, db_session):
    collection = await create_collection(client, student_token)
    named = await seed_post(db_session, student_profile.id)
    anonymous = await seed_post(db_session, student_profile.id, days=1, anonymous=True)
    draft = await seed_post(db_session, student_profile.id, status='DRAFT')
    base = f"/api/collections/{collection['id']}/posts"
    for post_id in (anonymous, draft):
        response = await client.put(f'{base}/{post_id}', headers=auth(student_token), json={})
        assert response.status_code == 400
        assert response.json()['details']['code'] == 'COLLECTION_POST_NOT_ALLOWED'
    for payload in ({'position': -1}, {'position': 2**31}, {'position': True}, {'unknown': 1}):
        assert (await client.put(f'{base}/{named}', headers=auth(student_token), json=payload)).status_code == 422
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 0
    for _ in range(2):
        assert (await client.put(f'{base}/{named}', headers=auth(student_token), json={})).status_code == 200
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 1
    for _ in range(2):
        assert (await client.delete(f'{base}/{named}', headers=auth(student_token))).status_code == 204
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 0


async def test_collection_list_keyset_and_malformed_cursor(client, student_token, student_profile, db_session):
    ids = []
    for name in ('One', 'Two', 'Three'):
        ids.append((await create_collection(client, student_token, name))['id'])
    await db_session.exec(text('UPDATE collections SET created_at=:stamp WHERE student_id=:student'),
        params={'stamp': datetime(2026, 1, 1, tzinfo=timezone.utc), 'student': student_profile.id})
    await db_session.commit()
    base = f'/api/students/{student_profile.id}/collections'
    first = (await client.get(base, headers=auth(student_token), params={'limit': 2})).json()
    assert first['has_more'] is True
    assert len(first['items']) == 2
    second = (await client.get(base, headers=auth(student_token), params={'limit': 2, 'cursor': first['next_cursor']})).json()
    assert len(second['items']) == 1
    assert [item['id'] for item in first['items'] + second['items']] == list(reversed(ids))
    assert second['next_cursor'] is None
    assert second['has_more'] is False
    assert set(item['id'] for item in first['items']).isdisjoint(item['id'] for item in second['items'])
    for cursor in ('not-json', ''):
        malformed = await client.get(base, headers=auth(student_token), params={'cursor': cursor})
        assert malformed.status_code == 400
        assert malformed.json()['details']['code'] == 'INVALID_CURSOR'


async def test_collection_cross_owner_mutations_and_other_authors_posts_are_not_found(client, student_token, student_profile, db_session):
    import uuid
    from app.core.security import create_access_token
    from app.models.user import User
    from app.models.student import Student
    from app.models.enums import Department, UserType

    uid = str(uuid.uuid4())
    peer_user = User(id=uid, email=f'{uid}@example.test', name='Peer', password_hash='unused', user_type=UserType.STUDENT)
    db_session.add(peer_user)
    await db_session.flush()
    peer = Student(user_id=uid, student_id=uid[:12], department=Department.CST, year=2)
    db_session.add(peer)
    await db_session.commit()
    token = create_access_token({'sub': uid})
    collection = await create_collection(client, student_token)
    path = f"/api/collections/{collection['id']}"
    assert (await client.patch(path, headers=auth(token), json={'name': 'Stolen'})).status_code == 404
    assert (await client.delete(path, headers=auth(token))).status_code == 404
    peer_post = await seed_post(db_session, peer.id)
    response = await client.put(f'{path}/posts/{peer_post}', headers=auth(student_token), json={})
    assert response.status_code == 404
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 0


async def test_hidden_members_stay_stored_but_never_displayed_and_collection_delete_retains_members(client, student_token, student_profile, admin_user, db_session):
    collection = await create_collection(client, student_token)
    posts = [await seed_post(db_session, student_profile.id, days=day) for day in (0, 1)]
    path = f"/api/collections/{collection['id']}"
    assert (await client.put(f'{path}/posts/{posts[0]}', headers=auth(student_token), json={})).status_code == 200
    await db_session.exec(text('''
        UPDATE posts SET hidden_at=CURRENT_TIMESTAMP, hidden_by_admin_id=:admin, hidden_reason='Moderation reason'
        WHERE id IN (:first,:second)
    '''), params={'admin': admin_user.id, 'first': posts[0], 'second': posts[1]})
    await db_session.commit()
    detail = await client.get(path, headers=auth(student_token))
    assert detail.json()['visible_post_count'] == 0
    page = await client.get(f'{path}/posts', headers=auth(student_token))
    assert page.json()['items'] == []
    assert (await client.put(f'{path}/posts/{posts[1]}', headers=auth(student_token), json={})).status_code in (400, 404)
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 1
    await db_session.exec(text('UPDATE posts SET hidden_at=NULL,hidden_by_admin_id=NULL,hidden_reason=NULL WHERE id=:id'), params={'id': posts[0]})
    await db_session.commit()
    page = (await client.get(f'{path}/posts', headers=auth(student_token))).json()
    assert [item['id'] for item in page['items']] == [posts[0]]
    assert (await client.delete(path, headers=auth(student_token))).status_code == 204
    assert (await db_session.exec(text('SELECT count(*) FROM collection_posts WHERE collection_id=:id'), params={'id': collection['id']})).scalar_one() == 1
    assert (await client.get(f'{path}/posts', headers=auth(student_token))).status_code == 404
