from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Future model modules must be imported here for Alembic discovery."""


# Import after Base is defined, including when Alembic imports this module.
from app.db import models  # noqa: E402,F401
