"""T22: actual Alembic upgrades and metadata parity on throwaway PostgreSQL."""
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlmodel import SQLModel

from app.models.writing import WRITING_TABLES
from app.models.user import User
from app.models.student import Student
from app.models.enums import UserType, Department
from tests.database import temporary_postgres

BASE = "d41c82f790ab"
REVISION = "f24a7b9c103e"  # writing revision under test
# Resolve the head instead of guessing its id: additive team migrations extend
# the chain without changing what this writing-migration test needs to verify.
HEAD = ScriptDirectory.from_config(Config("alembic.ini")).get_heads()[0]


def _verify_representative_index_plans(connection):
    """Exercise actual planner choices; no enable_seqscan/other planner hints."""
    with Session(connection) as session:
        users = [User(id=f"writing-plan-{i}", email=f"writing-plan-{i}@example.test",
            name="Planner Fixture", password_hash="not-a-real-password", user_type=UserType.STUDENT)
            for i in range(200)]
        session.add_all(users)
        session.flush()
        students = [Student(user_id=user.id, student_id=f"WRITING-PLAN-{i}",
            department=Department.CST, year=1) for i, user in enumerate(users)]
        session.add_all(students)
        session.commit()
        student_id = students[0].id
    connection.execute(text("""INSERT INTO posts(student_id,body,status,is_anonymous,
            published_at,published_date,created_at,hidden_at,hidden_by_admin_id,hidden_reason,deleted_at)
        SELECT s.id,repeat('x',500),'PUBLISHED',(g.n % 3 = 0),
            '2026-01-01'::timestamptz + g.n * interval '1 day',
            '2026-01-01'::date + g.n,
            '2026-01-01'::timestamptz + g.n * interval '1 day',
            CASE WHEN g.n % 11 = 0 THEN '2026-11-15'::timestamptz END,
            CASE WHEN g.n % 11 = 0 THEN 'writing-migration-test' END,
            CASE WHEN g.n % 11 = 0 THEN 'Planner fixture reason' END,
            CASE WHEN g.n % 13 = 0 THEN '2026-11-15'::timestamptz END
        FROM students s CROSS JOIN generate_series(1,100) AS g(n)
        WHERE s.student_id LIKE 'WRITING-PLAN-%'"""))
    connection.execute(text("ANALYZE posts"))
    queries = {
        "ix_writing_posts_feed": "SELECT * FROM posts WHERE status='PUBLISHED' AND hidden_at IS NULL AND deleted_at IS NULL ORDER BY published_at DESC,id DESC LIMIT 21",
        "ix_writing_posts_author": f"SELECT * FROM posts WHERE student_id={student_id} AND status='PUBLISHED' AND NOT is_anonymous AND hidden_at IS NULL AND deleted_at IS NULL ORDER BY published_at DESC,id DESC LIMIT 21",
        "ix_writing_posts_owner": f"SELECT * FROM posts WHERE student_id={student_id} ORDER BY created_at DESC,id DESC LIMIT 21",
        "ix_writing_posts_hidden": "SELECT * FROM posts WHERE status='PUBLISHED' AND hidden_at IS NOT NULL AND deleted_at IS NULL ORDER BY hidden_at DESC,id DESC LIMIT 21",
    }

    def index_names(node):
        names = {node["Index Name"]} if "Index Name" in node else set()
        for child in node.get("Plans", []):
            names.update(index_names(child))
        return names

    for expected_index, query in queries.items():
        plan = connection.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query)).scalar_one()[0]["Plan"]
        assert expected_index in index_names(plan), plan
    connection.commit()


def test_single_head_and_parent():
    scripts = ScriptDirectory.from_config(Config("alembic.ini"))
    heads = scripts.get_heads()
    assert heads == [HEAD]
    # New team migrations may extend the chain beyond the old head; require only
    # that the team registration revision is still an ancestor of the head.
    assert "e81f0ac2d903" in {revision.revision for revision in scripts.walk_revisions(head=HEAD)}
    # Later features may extend the chain beyond the writing migrations.
    assert REVISION in {revision.revision for revision in scripts.walk_revisions(head=heads[0])}
    assert scripts.get_revision(REVISION).down_revision == "e93f1a6b2c04"
    assert scripts.get_revision("e93f1a6b2c04").down_revision == BASE


def _snapshot(connection):
    inspector = inspect(connection)
    result = {}
    for table in WRITING_TABLES:
        name = table.name
        result[name] = {
            "columns": [(c["name"], str(c["type"]), c["nullable"], c["default"])
                        for c in inspector.get_columns(name)],
            "checks": {c["name"]: c["sqltext"] for c in inspector.get_check_constraints(name)},
            "unique": sorted((tuple(c["column_names"]), c["name"]) for c in inspector.get_unique_constraints(name)),
            "foreign_keys": sorted((tuple(f["constrained_columns"]), f["referred_table"],
                tuple(f["referred_columns"]), f["options"].get("ondelete")) for f in inspector.get_foreign_keys(name)),
            "indexes": sorted(connection.execute(text(
                "SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() AND tablename=:name"),
                {"name": name}).all()),
        }
    return result


def test_upgrade_constraints_metadata_parity_and_downgrade():
    # Independent from metadata-created global test_engine; never application DB.
    with temporary_postgres() as url:
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.connect() as connection:
                config = Config("alembic.ini")
                config.attributes["connection"] = connection
                command.upgrade(config, BASE)
                prior = set(inspect(connection).get_table_names())
                connection.commit()
                command.upgrade(config, REVISION)
                connection.commit()
                assert prior <= set(inspect(connection).get_table_names())
                assert {t.name for t in WRITING_TABLES} <= set(inspect(connection).get_table_names())
                assert "title" not in {c["name"] for c in inspect(connection).get_columns("posts")}
                migrated = _snapshot(connection)
                connection.commit()

                # Raw insert proves publication CHECK (no user rows needed).
                for sql in (
                    "INSERT INTO posts(student_id,status) VALUES(999,'BAD')",
                    "INSERT INTO posts(student_id,status) VALUES(999,'PUBLISHED')",
                    "INSERT INTO posts(student_id,like_count) VALUES(999,-1)",
                ):
                    try:
                        connection.execute(text(sql))
                    except IntegrityError as exc:
                        assert exc.orig.pgcode == "23514"  # CHECK, not merely missing FK
                    else:
                        raise AssertionError("Invalid row unexpectedly accepted")
                    finally:
                        connection.rollback()

                # Real persisted actor proves unconditional daily uniqueness,
                # unlimited NULL-date drafts, FK thread integrity and report rules.
                with Session(connection) as session:
                    user = User(id="writing-migration-test", email="writing@example.test", name="Writing Test",
                                password_hash="not-a-real-password", user_type=UserType.STUDENT)
                    session.add(user)
                    session.flush()
                    student = Student(user_id=user.id, student_id="WRITING-MIGRATION", department=Department.CST, year=1)
                    session.add(student)
                    session.commit()
                    student_id = student.id
                params = {"student": student_id}
                for _ in range(2):
                    connection.execute(text("INSERT INTO posts(student_id) VALUES(:student)"), params)
                published_id = connection.execute(text("""INSERT INTO posts(student_id,status,is_anonymous,published_at,published_date,deleted_at)
                    VALUES(:student,'PUBLISHED',true,'2026-11-15T00:30:00Z','2026-11-15',now()) RETURNING id"""), params).scalar_one()
                connection.commit()
                for sql, expected in (
                    ("INSERT INTO posts(student_id,status,published_at,published_date) VALUES(:student,'PUBLISHED','2026-11-15T12:00:00Z','2026-11-15')", "23505"),
                    ("INSERT INTO posts(student_id,status,published_at,published_date) VALUES(:student,'PUBLISHED','2026-11-16T00:00:00Z','2026-11-15')", "23514"),
                    ("INSERT INTO posts(student_id,hidden_at) VALUES(:student,now())", "23514"),
                    ("INSERT INTO reports(reporter_id,post_id,status,resolved_at,resolved_by_admin_id,resolution_reason) VALUES('writing-migration-test',:post,'RESOLVED',now(),'writing-migration-test','reason')", "23514"),
                    ("INSERT INTO reports(reporter_id) VALUES('writing-migration-test')", "23514"),
                ):
                    try:
                        connection.execute(text(sql), {**params, "post": published_id})
                    except IntegrityError as exc:
                        assert exc.orig.pgcode == expected
                    else:
                        raise AssertionError("Invalid row unexpectedly accepted")
                    finally:
                        connection.rollback()

                draft_id = connection.execute(text("SELECT id FROM posts WHERE status='DRAFT' ORDER BY id LIMIT 1")).scalar_one()
                root_id = connection.execute(text("INSERT INTO comments(post_id,student_id) VALUES(:post,:student) RETURNING id"),
                    {"post": published_id, "student": student_id}).scalar_one()
                connection.commit()
                try:
                    connection.execute(text("INSERT INTO comments(post_id,student_id,parent_id) VALUES(:post,:student,:parent)"),
                        {"post": draft_id, "student": student_id, "parent": root_id})
                except IntegrityError as exc:
                    assert exc.orig.pgcode == "23503"
                else:
                    raise AssertionError("Cross-post parent accepted")
                finally:
                    connection.rollback()

                _verify_representative_index_plans(connection)

                command.downgrade(config, BASE)
                connection.commit()
                assert set(inspect(connection).get_table_names()) == prior
                connection.commit()
                # Create same nine tables from SQLModel on the existing base schema.
                SQLModel.metadata.create_all(connection, tables=list(WRITING_TABLES))
                connection.commit()
                metadata = _snapshot(connection)
                assert metadata == migrated
        finally:
            engine.dispose()
