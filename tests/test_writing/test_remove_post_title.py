"""Title removal preserves existing post content and supports schema rollback."""
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from app.models.enums import Department, UserType
from app.models.student import Student
from app.models.user import User
from tests.database import temporary_postgres


def test_remove_title_from_existing_post_and_restore_empty_column():
    with temporary_postgres() as url:
        engine = create_engine(url.set(drivername="postgresql+psycopg2"))
        try:
            with engine.connect() as connection:
                config = Config("alembic.ini")
                config.attributes["connection"] = connection
                command.upgrade(config, "e93f1a6b2c04")
                connection.commit()
                with Session(connection) as session:
                    user = User(id="title-removal", email="title-removal@example.test",
                                name="Migration Test", password_hash="unused",
                                user_type=UserType.STUDENT)
                    session.add(user)
                    session.flush()
                    student = Student(user_id=user.id, student_id="TITLE-REMOVAL",
                                      department=Department.CST, year=1)
                    session.add(student)
                    session.flush()
                    student_id = student.id
                    session.commit()
                post_id = connection.execute(text("""
                    INSERT INTO posts(student_id, title, body)
                    VALUES (:student_id, 'Old title', 'Preserved body') RETURNING id
                """), {"student_id": student_id}).scalar_one()
                connection.commit()

                command.upgrade(config, "f24a7b9c103e")
                connection.commit()
                assert "title" not in {c["name"] for c in inspect(connection).get_columns("posts")}
                assert connection.execute(text("SELECT body, version FROM posts WHERE id=:id"),
                                          {"id": post_id}).one() == ("Preserved body", 1)
                connection.commit()

                command.downgrade(config, "e93f1a6b2c04")
                connection.commit()
                assert connection.execute(text("SELECT title, body FROM posts WHERE id=:id"),
                                          {"id": post_id}).one() == ("", "Preserved body")
        finally:
            engine.dispose()
