from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Future model modules must be imported here for Alembic discovery."""
