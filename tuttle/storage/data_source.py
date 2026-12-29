"""Access to the database of the active user."""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Type

import sqlmodel
from loguru import logger

from .data_dir import get_data_dir
from .user_db import create_user_db_engine

# ---------------------------------------------------------------------------
# Active per-user database path (module-level state)
# ---------------------------------------------------------------------------
_active_db_path: Path = get_data_dir() / "tuttle.db"


def set_active_db(path: Path) -> None:
    """Switch all new data-source instances to use *path* as their SQLite DB."""
    global _active_db_path
    _active_db_path = path
    logger.info(f"Active user DB set to: {path}")


def get_active_db() -> Path:
    """Return the path to the currently active per-user database."""
    return _active_db_path


class SQLModelDataSourceMixin:
    """Implements common methods for data sources that interact with SQLModel"""

    def __init__(
        self,
    ):
        db_path = f"sqlite:///{_active_db_path}"
        logger.debug(f"Creating {self.__class__.__name__} with db_path: {db_path}")
        # An engine of its own: a shared one would put every data source on one connection.
        self.db_engine = create_user_db_engine(_active_db_path)

    def create_session(self):
        return sqlmodel.Session(
            self.db_engine,
            expire_on_commit=False,
        )

    def query(self, entity_type: Type[sqlmodel.SQLModel]) -> List:
        """Queries the database for all instances of the given entity type."""
        logger.debug(f"querying {entity_type}")
        with self.create_session() as session:
            entities = session.exec(sqlmodel.select(entity_type)).all()
            self._hydrate(entities)
        if len(entities) == 0:
            logger.warning(f"No instances of {entity_type} found")
        else:
            logger.debug(f"Found {len(entities)} instances of {entity_type}")
        return entities

    def query_by_id(
        self,
        entity_type: Type[sqlmodel.SQLModel],
        entity_id: int,
    ) -> Optional[sqlmodel.SQLModel]:
        """Queries the database for an instance of the given entity type with the given id."""
        logger.debug(f"querying {entity_type} by id={entity_id}")
        with self.create_session() as session:
            entity = session.exec(sqlmodel.select(entity_type).where(entity_type.id == entity_id)).one()
            self._hydrate([entity])
        if entity is None:
            logger.warning(f"No instance of {entity_type} found with id={entity_id}")
        else:
            logger.info(f"Found instance of {entity_type} with id={entity_id}")
        return entity

    @staticmethod
    def _hydrate(entities, _depth: int = 2):
        """Touch relationship attributes while the session is still open.

        This forces SQLAlchemy to load them (via whatever lazy strategy the
        model declares) so that ``to_rpc_dict()`` can access them after the
        session closes.
        """
        if _depth <= 0 or not entities:
            return
        sample = entities[0]
        rels = getattr(sample, "__rpc_relationships__", None)
        if not rels:
            return
        names = list(rels.keys()) if isinstance(rels, dict) else list(rels)
        projections = rels if isinstance(rels, dict) else {n: None for n in names}
        for entity in entities:
            for name in names:
                value = getattr(entity, name, None)
                if value is None or projections[name] is not None:
                    continue
                children = value if isinstance(value, list) else [value]
                SQLModelDataSourceMixin._hydrate(children, _depth - 1)

    def query_where(
        self,
        entity_type: Type[sqlmodel.SQLModel],
        field_name: str,
        field_value: Any,
    ) -> List:
        """Queries the database for all instances of the given entity type that have the given field value"""
        logger.debug(f"querying {entity_type} by {field_name}={field_value}")
        with self.create_session() as session:
            entities = session.exec(sqlmodel.select(entity_type).where(getattr(entity_type, field_name) == field_value)).all()
        if len(entities) == 0:
            logger.warning(f"No instances of {entity_type} found")
        else:
            logger.info(f"Found {len(entities)} instances of {entity_type}")
        return entities

    def query_the_only(self, entity_type: Type[sqlmodel.SQLModel]) -> sqlmodel.SQLModel:
        """Queries the database for the only instance of the given entity type. Raises an error if there are more than one"""
        entities = self.query(entity_type)
        if len(entities) > 1:
            raise Exception(f"More than one {entity_type} found")
        elif len(entities) == 1:
            return entities[0]
        else:
            return None

    def store(self, entity: sqlmodel.SQLModel):
        """Stores the given entity in the database"""
        # logger.debug(f"storing {entity}")
        with self.create_session() as session:
            # Use merge instead of add so that any relationship attributes
            # pointing to detached instances (from prior sessions) are
            # re-attached in the current session, avoiding DetachedInstanceError.
            merged = session.merge(entity)
            session.commit()
            session.refresh(merged)
            # Copy DB-generated values (e.g. auto-incremented id) back to the
            # original entity so callers see the updated state.
            if getattr(entity, "id", None) is None and getattr(merged, "id", None):
                entity.id = merged.id

    def delete_by_id(self, entity_type: Type[sqlmodel.SQLModel], entity_id: int):
        """Deletes the entity of the given type with the given id from the database.

        Uses ORM-level delete so that cascade relationships are honoured.
        Raises ``sqlalchemy.exc.IntegrityError`` when a foreign-key
        constraint prevents the deletion (e.g. entity is still referenced).
        """
        logger.debug(f"deleting {entity_type} with id={entity_id}")
        with self.create_session() as session:
            entity = session.get(entity_type, entity_id)
            if entity is None:
                raise ValueError(f"{entity_type.__name__} with id={entity_id} not found")
            session.delete(entity)
            session.commit()
