"""Base classes of the intents."""

from __future__ import annotations

import datetime
import functools
from abc import ABC
from typing import Any, List, Mapping, Type

import sqlalchemy
import sqlmodel
from loguru import logger
from pydantic import ValidationError

from ...storage.data_source import SQLModelDataSourceMixin
from .intent_result import IntentResult


def coerce_dates(data: dict) -> dict:
    """Convert ISO date strings to ``datetime.date`` for ``*_date`` keys."""
    for k in list(data):
        if k.endswith("_date"):
            v = data[k]
            if v == "" or v is None:
                data[k] = None
            elif isinstance(v, str) and len(v) >= 10:
                try:
                    data[k] = datetime.date.fromisoformat(v[:10])
                except ValueError:
                    pass
    return data


def validation_error_message(exc: ValidationError) -> str:
    """Say what is wrong with each field. A rule for the entry as a whole speaks for itself."""
    parts = []
    for err in exc.errors():
        loc = err.get("loc") or ()
        if not loc:
            parts.append(err["msg"].removeprefix("Value error, "))
            continue
        label = str(loc[0]).removesuffix("_id").replace("_", " ")
        label = label[:1].upper() + label[1:]  # keeps "VAT rate" from becoming "Vat rate"
        if err.get("type") == "missing" or err.get("input", ...) is None:
            parts.append(f"{label} is required.")
            continue
        msg = err.get("msg", "invalid value")
        if msg.startswith("Value error, "):
            msg = msg.removeprefix("Value error, ")
        parts.append(f"{label}: {msg}")
    return "; ".join(parts) or "Validation failed."


def _describe_arguments(arguments: Mapping[str, Any]) -> str:
    """Name the arguments of a call for the log, which users copy into bug reports.

    Only ids keep their value. The others may be business data, a password or
    a whole file.
    """
    return ", ".join(
        f"{name}={value}" if isinstance(value, int) and name.split("_")[-1] == "id" else name
        for name, value in arguments.items()
    )


class Intent(ABC):
    """Abstract base class for intent classes."""

    def __getattribute__(self, name):
        """Logs all calls to methods of this class, without the values of their arguments."""
        attr = object.__getattribute__(self, name)
        if callable(attr) and not isinstance(attr, type):

            @functools.wraps(attr)
            def wrapped(*args, **kwargs):
                class_name = self.__class__.__name__
                logger.debug(f"Intent: {class_name}:{name} called with: {_describe_arguments(kwargs)}")
                return attr(*args, **kwargs)

            return wrapped
        return attr


class CrudIntent(SQLModelDataSourceMixin, Intent):
    """Generic CRUD intent that combines data access and business logic.

    Subclasses must set ``entity_type`` to the SQLModel class they manage.

    Declarative hooks for ``save_from_dict``::

        __save_nested__  = {"address": Address}   # nested relationship objects
        __save_skip__    = {"some_backref"}        # extra fields to ignore

    Override ``_validated_save`` to add validation before the final save.

    ``deletion_guards`` is a list of ``(relationship_attr, label, display_func)``
    tuples that produce user-friendly messages when related records still
    reference this entity.
    """

    entity_type: Type[sqlmodel.SQLModel]
    entity_name: str = ""
    deletion_guards: List[tuple] = []
    __save_nested__: dict = {}
    __save_skip__: set = set()

    def __init__(self):
        SQLModelDataSourceMixin.__init__(self)
        if not self.entity_name:
            self.entity_name = self.entity_type.__name__

    # -- Generic CRUD ----------------------------------------------------------

    def get_all(self) -> IntentResult:
        """Fetch all entities of this type."""
        try:
            entities = self.query(self.entity_type)
            return IntentResult(was_intent_successful=True, data=entities)
        except Exception as e:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to load {self.entity_name}s.",
                log_message=f"{self.__class__.__name__}.get_all: {e}",
                exception=e,
            )

    def get_all_as_map(self) -> Mapping[int, Any]:
        """Fetch all entities as {id: entity} dict."""
        result = self.get_all()
        if result.was_intent_successful:
            return {entity.id: entity for entity in result.data}
        result.log_message_if_any()
        return {}

    def get_by_id(self, entity_id) -> IntentResult:
        """Fetch a single entity by its id."""
        try:
            entity = self.query_by_id(self.entity_type, entity_id)
            return IntentResult(was_intent_successful=True, data=entity)
        except Exception as e:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to load {self.entity_name}.",
                log_message=f"{self.__class__.__name__}.get_by_id({entity_id}): {e}",
                exception=e,
            )

    def save(self, entity) -> IntentResult:
        """Create or update an entity."""
        try:
            self.store(entity)
            return IntentResult(was_intent_successful=True, data=entity)
        except Exception as e:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to save {self.entity_name}.",
                log_message=f"{self.__class__.__name__}.save: {e}",
                exception=e,
            )

    def delete(self, entity_id) -> IntentResult:
        """Delete an entity by its id.

        Checks ``deletion_guards`` first to produce a user-friendly message
        when related records still reference this entity.  Falls back to the
        database-level ``IntegrityError`` as a safety net.
        """
        if self.deletion_guards:
            result = self.get_by_id(entity_id)
            if not result.was_intent_successful:
                return result
            entity = result.data
            for attr, label, display_fn in self.deletion_guards:
                related = getattr(entity, attr, None) or []
                if related:
                    names = ", ".join(display_fn(r) for r in related)
                    entity_desc = getattr(entity, "name", None) or getattr(entity, "title", f"#{entity_id}")
                    return IntentResult(
                        was_intent_successful=False,
                        error_msg=(
                            f"Cannot delete {self.entity_name} '{entity_desc}' because it is referenced by {label}: {names}"
                        ),
                    )
        try:
            self.delete_by_id(self.entity_type, entity_id)
            return IntentResult(was_intent_successful=True)
        except sqlalchemy.exc.IntegrityError as e:
            return IntentResult(
                was_intent_successful=False,
                error_msg=(f"Cannot delete this {self.entity_name} because it is still referenced by other records."),
                log_message=f"{self.__class__.__name__}.delete({entity_id}): {e}",
                exception=e,
            )
        except Exception as e:
            return IntentResult(
                was_intent_successful=False,
                error_msg=f"Failed to delete {self.entity_name}.",
                log_message=f"{self.__class__.__name__}.delete({entity_id}): {e}",
                exception=e,
            )

    # -- Toggle helpers --------------------------------------------------------

    def toggle_completed(self, entity=None, *, id=None) -> IntentResult:
        """Toggle is_completed and save. Accepts entity or id."""
        if entity is None:
            if id is None:
                return IntentResult(was_intent_successful=False, error_msg="No entity or id provided")
            result = self.get_by_id(id)
            if not result.was_intent_successful or not result.data:
                return result
            entity = result.data
        entity.is_completed = not entity.is_completed
        result = self.save(entity)
        if not result.was_intent_successful:
            entity.is_completed = not entity.is_completed
        result.data = entity
        return result

    # -- Generic dict → entity save --------------------------------------------

    def save_from_dict(self, data: dict) -> IntentResult:
        """Create or update an entity from a plain dict.

        Handles date coercion, FK references (``{rel: {id: N}}``),
        nested relationships declared in ``__save_nested__``, and
        create-vs-update branching.  Calls ``_validated_save`` at the end.
        """
        data = coerce_dates(dict(data))
        entity_id = data.pop("id", None)

        # Resolve FK references: {"rel": {"id": N}} → rel_id = N
        for k, v in list(data.items()):
            if isinstance(v, dict) and set(v.keys()) == {"id"}:
                fk = f"{k}_id"
                if hasattr(self.entity_type, fk):
                    data[fk] = v["id"]
                    del data[k]

        # Extract declared nested relationship data.
        # A missing key → no change.  An explicit None → clear the relationship.
        _SENTINEL = object()
        nested_raw: dict[str, dict | None] = {}
        for field in self.__save_nested__:
            val = data.pop(field, _SENTINEL)
            if val is not _SENTINEL:
                nested_raw[field] = val or None  # treat {} / falsy as None
            data.pop(f"{field}_id", None)

        skip = self.__save_skip__ | set(self.__save_nested__)
        clean = {k: v for k, v in data.items() if not k.startswith("_") and k not in skip}

        if entity_id:
            result = self.get_by_id(entity_id)
            if not result.was_intent_successful or not result.data:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=f"{self.entity_name} not found",
                )
            entity = result.data
            for k, v in clean.items():
                setattr(entity, k, v)
            self._apply_nested(entity, nested_raw)
        else:
            try:
                entity = self.entity_type.model_validate(clean)
            except ValidationError as exc:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=validation_error_message(exc),
                    exception=exc,
                )
            # Set afterwards: model_validate() ignores relationships.
            for field, child in self._build_nested(nested_raw).items():
                setattr(entity, field, child)

        try:
            validated = self.entity_type.model_validate(entity.model_dump())
        except ValidationError as exc:
            return IntentResult(
                was_intent_successful=False,
                error_msg=validation_error_message(exc),
                exception=exc,
            )
        if entity_id:
            # setattr left the payload's raw values on the tracked entity, so an
            # enum field holds e.g. "fixed_price" rather than the member. SQLAlchemy
            # would accept that on flush, but the validators run first and compare
            # against enum members, so take the coerced values instead.
            for k in clean:
                if k in self.entity_type.model_fields:
                    setattr(entity, k, getattr(validated, k))

        return self._validated_save(entity)

    def get_field_requirements(self) -> IntentResult:
        """Return field metadata derived from the model schema.

        The model class is the single source of truth for which fields are
        required.  This RPC endpoint exposes that information to the frontend
        so forms can render indicators without manual duplication.
        """
        fields = {}
        for name, field_info in self.entity_type.model_fields.items():
            if name == "id" or name.endswith("_id"):
                continue
            annotation = field_info.annotation
            origin = getattr(annotation, "__origin__", None)
            if origin is list:
                continue
            label = field_info.description or name.replace("_", " ").title()
            fields[name] = {
                "required": field_info.is_required(),
                "label": label,
            }
        return IntentResult(was_intent_successful=True, data=fields)

    def _validated_save(self, entity) -> IntentResult:
        """Hook for subclasses to add domain validation before saving."""
        return self.save(entity)

    def _apply_nested(self, entity, nested_raw: dict):
        """Update or create nested relationship objects on an existing entity."""
        for field, raw in nested_raw.items():
            if raw is None:
                # Explicit null → clear the relationship
                setattr(entity, field, None)
                setattr(entity, f"{field}_id", None)
                continue
            model_cls = self.__save_nested__[field]
            existing = getattr(entity, field, None)
            if existing:
                for k, v in raw.items():
                    if k != "id" and not k.startswith("_"):
                        setattr(existing, k, v)
            else:
                clean = {k: v for k, v in raw.items() if k != "id" and not k.startswith("_")}
                setattr(entity, field, model_cls(**clean))

    def _build_nested(self, nested_raw: dict) -> dict:
        """Construct nested objects for a new entity."""
        result = {}
        for field, raw in nested_raw.items():
            if not raw:
                continue
            model_cls = self.__save_nested__[field]
            clean = {k: v for k, v in raw.items() if k != "id" and not k.startswith("_")}
            result[field] = model_cls(**clean)
        return result
