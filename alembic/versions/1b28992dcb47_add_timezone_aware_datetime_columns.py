"""add timezone aware datetime columns

Revision ID: 1b28992dcb47
Revises: abdfc5225651
Create Date: 2025-01-20 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision: str = '1b28992dcb47'
down_revision: Union[str, None] = 'abdfc5225651'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """
    Upgrade all datetime columns to TIMESTAMP WITH TIME ZONE.
    
    This migration only applies to PostgreSQL. SQLite doesn't support
    timezone-aware timestamps at the database level, but the application
    code will handle timezone-aware datetimes correctly.
    """
    # Get the database connection to check if it's PostgreSQL
    conn = op.get_bind()
    inspector = inspect(conn)
    dialect_name = conn.dialect.name
    
    # Only apply changes for PostgreSQL
    if dialect_name == 'postgresql':
        # List of all tables and their datetime columns that need updating
        datetime_columns = {
            'activities': [
                'registration_open', 'registration_close', 'start_date', 'end_date',
                'created_at', 'updated_at', 'published_at'
            ],
            'activity_sessions': [
                'start_time', 'end_time', 'created_at'
            ],
            'attendance_windows': [
                'opens_at', 'closes_at', 'created_at'
            ],
            'attendance_checks': [
                'scanned_at'
            ],
            'activity_registrations': [
                'registered_at', 'withdrawn_at', 'cancelled_at'
            ],
            'stamps': [
                'earned_on', 'revoked_at'
            ],
            'certificates': [
                'issued_on', 'revoked_at'
            ],
            'registration_waitlist': [
                'joined_at', 'promoted_at'
            ],
            'users': [
                'created_at', 'last_login'
            ],
            'students': [
                'created_at'
            ],
            'organizations': [
                'created_at'
            ],
            'organization_roles': [
                'assigned_at', 'deactivated_at'
            ],
            'stamp_rules': [
                'created_at'
            ],
        }
        
        # Alter each column to TIMESTAMP WITH TIME ZONE
        for table_name, columns in datetime_columns.items():
            # Check if table exists
            if table_name in inspector.get_table_names():
                for column_name in columns:
                    # Check if column exists before altering
                    if column_name in [col['name'] for col in inspector.get_columns(table_name)]:
                        # PostgreSQL: Alter column type to TIMESTAMP WITH TIME ZONE
                        # Existing data will be preserved (PostgreSQL handles conversion)
                        op.execute(
                            f"""
                            ALTER TABLE {table_name} 
                            ALTER COLUMN {column_name} 
                            TYPE TIMESTAMP WITH TIME ZONE 
                            USING {column_name}::TIMESTAMP WITH TIME ZONE
                            """
                        )
    elif dialect_name == 'sqlite':
        # SQLite doesn't support timezone-aware timestamps at DB level
        # The application code (SQLModel) will handle timezone-aware datetimes
        # No database changes needed for SQLite
        pass


def downgrade() -> None:
    """
    Downgrade datetime columns back to TIMESTAMP (without timezone).
    
    Note: This will lose timezone information. Only use if absolutely necessary.
    """
    conn = op.get_bind()
    inspector = inspect(conn)
    dialect_name = conn.dialect.name
    
    # Only apply changes for PostgreSQL
    if dialect_name == 'postgresql':
        # List of all tables and their datetime columns
        datetime_columns = {
            'activities': [
                'registration_open', 'registration_close', 'start_date', 'end_date',
                'created_at', 'updated_at', 'published_at'
            ],
            'activity_sessions': [
                'start_time', 'end_time', 'created_at'
            ],
            'attendance_windows': [
                'opens_at', 'closes_at', 'created_at'
            ],
            'attendance_checks': [
                'scanned_at'
            ],
            'activity_registrations': [
                'registered_at', 'withdrawn_at', 'cancelled_at'
            ],
            'stamps': [
                'earned_on', 'revoked_at'
            ],
            'certificates': [
                'issued_on', 'revoked_at'
            ],
            'registration_waitlist': [
                'joined_at', 'promoted_at'
            ],
            'users': [
                'created_at', 'last_login'
            ],
            'students': [
                'created_at'
            ],
            'organizations': [
                'created_at'
            ],
            'organization_roles': [
                'assigned_at', 'deactivated_at'
            ],
            'stamp_rules': [
                'created_at'
            ],
        }
        
        # Alter each column back to TIMESTAMP (without timezone)
        for table_name, columns in datetime_columns.items():
            if table_name in inspector.get_table_names():
                for column_name in columns:
                    if column_name in [col['name'] for col in inspector.get_columns(table_name)]:
                        op.execute(
                            f"""
                            ALTER TABLE {table_name} 
                            ALTER COLUMN {column_name} 
                            TYPE TIMESTAMP 
                            USING {column_name}::TIMESTAMP
                            """
                        )
    elif dialect_name == 'sqlite':
        # No changes needed for SQLite
        pass
