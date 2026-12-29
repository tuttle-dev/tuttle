"""Object model — the single source of truth for the database schema.

SCHEMA CHANGE WORKFLOW
======================
Any change to a SQLModel class in this file (new column, renamed field,
new table, new relationship) is a schema change. You MUST follow up with:

    1. just migrate "<describe change>"
       (alias for `alembic revision --autogenerate -m ...`)
    2. Review the generated script in tuttle/migrations/versions/
       — especially CHECK FOR drop_column + add_column PAIRS that
       represent renames; replace them with op.alter_column(...,
       new_column_name=...) to preserve data.
    3. Commit model.py AND the new migration script TOGETHER.

DO NOT edit user databases manually. DO NOT add ALTER TABLE strings here
or elsewhere — Alembic derives all DDL from SQLModel.metadata.

See tuttle/migrations/README.md and .ai/rules/schema-migrations.md
for the full rationale.
"""

import calendar
import datetime
import enum
import re
from decimal import ROUND_HALF_UP, Decimal
from typing import List, Literal, NamedTuple, Optional, Type

import pandas
import sqlalchemy
from pydantic import BaseModel, NaiveDatetime, condecimal, model_validator, validator
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Field, Relationship, SQLModel

from .i18n import SUPPORTED, fmt_currency, fmt_quantity
from .storage.data_dir import get_data_dir

DocumentType = Literal["invoice", "reminder", "deposit", "final"]


class ContractType(enum.Enum):
    """How a contract is priced. The single discriminator that decides
    whether a contract is time-based (a ``rate`` per unit) or fixed-price
    (a single ``fixed_price``). A contract is always exactly one of these.
    """

    time_based = "time_based"
    fixed_price = "fixed_price"

    def __str__(self):
        """The stored value."""
        return str(self.value)


class ChargeBasis(enum.Enum):
    """How an additional contract charge is quantified on an invoice.

    ``per_unit`` charges scale with the billed time quantity — three billed
    days of work carry three daily fees. The other two are flat: one is
    repeated on every invoice, the other is billed a single time over the
    whole life of the contract.
    """

    per_unit = "per_unit"
    per_invoice = "per_invoice"
    once = "once"

    def __str__(self):
        """The stored value."""
        return str(self.value)


# How often something recurs, such as billing. A comment, because a docstring
# would go into the schema that document import sends to the language model.
class Cycle(enum.Enum):
    hourly = "hourly"
    daily = "daily"
    weekly = "weekly"
    monthly = "monthly"
    quarterly = "quarterly"
    yearly = "yearly"

    def __str__(self):
        """The stored value."""
        return str(self.value)


# The unit a rate is agreed for. A comment for the same reason.
class TimeUnit(enum.Enum):
    hour = "hour"
    day = "day"

    @property
    def abbrev(self) -> str:
        """Short display label, e.g. 'h' or 'd'."""
        _abbrevs = {TimeUnit.hour: "h", TimeUnit.day: "d"}
        return _abbrevs.get(self, self.value)

    def __str__(self):
        """The stored value."""
        return str(self.value)


class RpcMixin:
    """Mixin that auto-serialises SQLModel objects for RPC transport.

    Class-level declarations::

        __rpc_relationships__ = ("address",)                       # full dump
        __rpc_relationships__ = {"projects": ("id", "title")}      # field projection
        __rpc_computed__      = ("sum", "total", "status")         # @property values
    """

    __rpc_relationships__: tuple | dict = ()
    __rpc_computed__: tuple = ()

    def to_rpc_dict(self, _depth: int = 2) -> dict:
        d = self.model_dump()
        for prop in self.__rpc_computed__:
            d[prop] = getattr(self, prop, None)
        if _depth <= 0:
            return d
        rels = self.__rpc_relationships__
        items = rels.items() if isinstance(rels, dict) else ((r, None) for r in rels)
        for rel_name, projection in items:
            value = getattr(self, rel_name, None)
            if value is None:
                continue
            if isinstance(value, list):
                d[rel_name] = [_project(v, projection, _depth - 1) for v in value]
            else:
                d[rel_name] = _project(value, projection, _depth - 1)
        return d


def _project(obj, projection, depth: int):
    if projection:
        return {f: getattr(obj, f, None) for f in projection}
    if hasattr(obj, "to_rpc_dict"):
        return obj.to_rpc_dict(_depth=depth)
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return obj


def to_dataframe(items: List[Type[BaseModel]]) -> pandas.DataFrame:
    """Convert list of pydantic model items to DataFrame.

    Args:
        items (List[Type[BaseModel]]): [description]

    Returns:
        pandas.DataFrame: [description]
    """
    return pandas.DataFrame.from_records([item.dict() for item in items])


class Address(RpcMixin, SQLModel, table=True):
    """Postal address."""

    id: Optional[int] = Field(default=None, primary_key=True)
    street: str = Field(default="", description="Street name")
    number: str = Field(default="", description="House or building number")
    city: str = Field(default="", description="City or town")
    postal_code: str = Field(default="", description="Postal / ZIP code")
    country: str = Field(default="", description="Country name")
    users: List["User"] = Relationship(back_populates="address")
    contacts: List["Contact"] = Relationship(back_populates="address")
    clients: List["Client"] = Relationship(back_populates="address")

    @property
    def printed(self):
        """Print address in common format."""
        return f"{self.street} {self.number}\n{self.postal_code} {self.city}\n{self.country}"

    @property
    def html(self):
        """Print address in common format."""
        return f"{self.street} {self.number}<br>{self.postal_code} {self.city}<br>{self.country}"

    @property
    def is_empty(self) -> bool:
        """True if all fields are empty."""
        return all(
            [
                not self.street,
                not self.number,
                not self.city,
                not self.postal_code,
                not self.country,
            ]
        )


class User(RpcMixin, SQLModel, table=True):
    """User of the application, a freelancer."""

    __rpc_relationships__ = ("address", "bank_accounts")

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    subtitle: str = Field(description="Role or job title of the user, e.g. 'Freelance web developer'.")
    website: Optional[str] = Field(
        default=None,
        description="URL of the user's website.",
    )
    email: str = Field(description="Email address of the user.")
    phone_number: Optional[str] = Field(
        default=None,
        description="Phone number of the user.",
    )
    profile_photo_path: Optional[str] = Field(default=None)
    address_id: Optional[int] = Field(default=None, foreign_key="address.id")
    address: Optional[Address] = Relationship(
        back_populates="users",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    operating_country: str = Field(
        default="",
        description="Country whose tax system and currency the freelancer operates under.",
    )
    VAT_number: Optional[str] = Field(
        default=None,
        description="Value Added Tax number of the user, legally required for invoices.",
    )
    tax_number: Optional[str] = Field(
        default=None,
        description="Tax number (Steuernummer) of the user. Required on invoices "
        "outside the scope of VAT, where EN16931 BR-O-02 forbids the VAT number.",
    )
    # User 1:n BankAccount
    bank_accounts: List["BankAccount"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={
            "lazy": "subquery",
            "cascade": "all, delete-orphan",
            "order_by": "BankAccount.id",
        },
    )
    logo: Optional[str] = Field(
        default=None,
        description="Logo image as a data URI (data:image/...;base64,...), shown on documents.",
    )
    signature: Optional[str] = Field(
        default=None,
        description="Hand-written signature as a data URI (data:image/png;base64,...), shown on documents.",
    )
    accent_color: Optional[str] = Field(
        default=None,
        description="Hex accent color for branding (e.g. '#C8281E'). Used in invoice templates and other documents.",
    )

    @property
    def bank_account(self) -> Optional["BankAccount"]:
        """The user's default bank account.

        Backwards-compatible view over ``bank_accounts``: the account marked
        default, else the first one. Invoices prefer the bank account named on
        their contract and fall back to this.
        """
        return next((a for a in self.bank_accounts if a.is_default), None) or next(iter(self.bank_accounts), None)


class BankAccount(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    IBAN: str
    BIC: str
    is_default: bool = Field(
        default=False,
        description="Whether this is the user's default account, used when an "
        "invoice's contract names no bank account of its own.",
    )
    # username: str  # online banking user name
    user_id: Optional[int] = Field(default=None, foreign_key="user.id", ondelete="CASCADE")
    user: Optional[User] = Relationship(back_populates="bank_accounts")
    contracts: List["Contract"] = Relationship(
        back_populates="bank_account",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )


class Contact(RpcMixin, SQLModel, table=True):
    """An entry in the address book."""

    __rpc_relationships__ = ("address",)

    id: Optional[int] = Field(default=None, primary_key=True)
    first_name: Optional[str] = Field(default="", description="First / given name")
    last_name: Optional[str] = Field(default="", description="Last / family name")
    company: Optional[str] = Field(default=None, description="Company or organisation name")
    email: Optional[str] = Field(default=None, description="Email address")
    address_id: Optional[int] = Field(default=None, foreign_key="address.id")
    address: Optional[Address] = Relationship(back_populates="contacts", sa_relationship_kwargs={"lazy": "subquery"})
    invoicing_contact_of: List["Client"] = Relationship(
        back_populates="invoicing_contact",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )
    # Many-to-many clients via association object
    client_contacts: List["ClientContact"] = Relationship(
        back_populates="contact",
        sa_relationship_kwargs={"lazy": "subquery", "cascade": "all, delete-orphan"},
    )

    # VALIDATORS
    @validator("first_name", "last_name", pre=True)
    def strip_name(cls, v):
        if v is None:
            return ""
        return str(v).strip()

    @validator("email")
    def email_validator(cls, v):
        """Validate email address format."""
        if v is None or v == "":
            return v
        if not re.match(r"[^@]+@[^@]+\.[^@]+", v):
            raise ValueError("Not a valid email address")
        return v

    @model_validator(mode="after")
    def has_name(self):
        """Require something that tells the contact apart from others."""
        if not (self.name or "").strip():
            raise ValueError("Enter a first name, a last name or a company.")
        return self

    @property
    def name(self):
        if self.first_name and self.last_name:
            return f"{self.first_name} {self.last_name}"
        elif self.first_name:
            return self.first_name
        elif self.last_name:
            return self.last_name
        elif self.company:
            return self.company
        else:
            return None


class ClientContact(SQLModel, table=True):
    """Association between Client and Contact with an optional role.

    Enables many-to-many: a client can have multiple contacts (project lead,
    accountant, …) and a contact can represent multiple clients.
    """

    __tablename__ = "clientcontact"

    id: Optional[int] = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", ondelete="CASCADE")
    contact_id: int = Field(foreign_key="contact.id", ondelete="CASCADE")
    role: Optional[str] = Field(
        default=None,
        description="Role of the contact for this client, e.g. 'invoicing', 'project lead'.",
    )

    client: "Client" = Relationship(
        back_populates="client_contacts",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    contact: "Contact" = Relationship(
        back_populates="client_contacts",
        sa_relationship_kwargs={"lazy": "subquery"},
    )


class Client(RpcMixin, SQLModel, table=True):
    """A client the freelancer has contracted with.

    A client can be a company or a natural person.  It may optionally
    have an invoicing contact (a person to address invoices to) and/or
    its own address.
    """

    __rpc_relationships__ = ("invoicing_contact", "address")

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(
        description="Name of the client.",
        sa_column_kwargs={"unique": True},
    )
    vat_number: Optional[str] = Field(
        default=None,
        description="VAT identification number of the client (for e-invoicing).",
    )
    buyer_reference: Optional[str] = Field(
        default=None,
        description="Reference the client wants on e-invoices, such as the Leitweg-ID of a German authority.",
    )
    language: Optional[str] = Field(
        default=None,
        description="Language of invoices, timesheets and emails for this client. None means the app-wide default.",
    )
    # Client n:1 Address (optional, for direct invoicing)
    address_id: Optional[int] = Field(default=None, foreign_key="address.id")
    address: Optional[Address] = Relationship(
        back_populates="clients",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    # Client n:1 invoicing Contact (kept for backward compat)
    invoicing_contact_id: Optional[int] = Field(default=None, foreign_key="contact.id", ondelete="RESTRICT")
    invoicing_contact: Optional[Contact] = Relationship(
        back_populates="invoicing_contact_of",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    contracts: List["Contract"] = Relationship(
        back_populates="client",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )
    # Many-to-many contacts via association object
    client_contacts: List["ClientContact"] = Relationship(
        back_populates="client",
        sa_relationship_kwargs={"lazy": "subquery", "cascade": "all, delete-orphan"},
    )

    @validator("language")
    def language_must_have_catalog(cls, v):
        if not v:
            return None
        if v not in SUPPORTED:
            raise ValueError(f"Documents are not available in '{v}'. Choose one of: {', '.join(SUPPORTED.values())}.")
        return v

    @property
    def invoice_recipient_contact(self) -> Optional[Contact]:
        """Contact invoices go to: the invoicing contact the user chose. Any contact can be it, whatever its role."""
        return self.invoicing_contact

    def missing_invoice_email(self) -> str:
        """What to do so invoices to this client can be emailed."""
        if self.invoicing_contact:
            name = self.invoicing_contact.name or "the invoicing contact"
            return f"Add an email address to {name}, the invoicing contact of {self.name}."
        return f"Choose an invoicing contact for {self.name}."

    @property
    def invoice_recipient_address(self) -> Optional["Address"]:
        """Address for invoices: prefer contact address, fall back to client address."""
        contact = self.invoice_recipient_contact
        if contact and contact.address:
            return contact.address
        return self.address


class TaxCategory(enum.Enum):
    """VAT category of a supply, as UNTDID 5305 codes used verbatim by EN16931.

    ``outside_scope`` is not the same as ``zero_rated``: a zero-rated supply is
    taxable at 0%, while a supply outside the scope of tax is not taxable at all
    (e.g. B2B services to a non-EU recipient, where the place of supply is the
    recipient's country under §3a (2) UStG / Art. 44 VAT Directive).
    """

    standard = "S"
    zero_rated = "Z"
    outside_scope = "O"


def normalize_vat_rate(value) -> Decimal:
    """Coerce a VAT rate into the canonical [0, 1] fraction form.

    Accepts a number, str, or Decimal. Values in (1, 100] are treated as
    percent and divided by 100 (so ``19`` → ``0.19``). Values > 100 or < 0
    raise ``ValueError`` — they cannot be silently corrected.

    This is the single source of truth for VAT-rate sanity; call it on
    every ingress path (intent save, LLM mapping, manual scripts).
    """
    if value is None:
        raise ValueError("VAT rate cannot be None")
    try:
        d = Decimal(str(value))
    except Exception as e:
        raise ValueError(f"VAT rate must be numeric, got {value!r}") from e
    if d < 0:
        raise ValueError(f"VAT rate must be non-negative, got {d}")
    if d > Decimal("100"):
        raise ValueError(f"VAT rate {d} is out of range (expected fraction 0–1 or percent 0–100)")
    if d > Decimal("1"):
        d = d / Decimal("100")
    return d


def normalize_tax_category(value) -> TaxCategory:
    """Coerce a tax category into a ``TaxCategory``, accepting UNTDID codes.

    ``"O"``, ``"outside_scope"`` and ``TaxCategory.outside_scope`` all resolve
    to the same member, so RPC payloads, database rows and Python callers can
    share one ingress path.
    """
    if value is None:
        raise ValueError("Tax category cannot be None")
    if isinstance(value, TaxCategory):
        return value
    try:
        return TaxCategory(value)
    except ValueError:
        pass
    try:
        return TaxCategory[value]
    except KeyError as e:
        raise ValueError(f"Unknown tax category {value!r}") from e


class VatCategoryMixin:
    """Shared VAT rate/category normalisation and the invariant binding them."""

    def validate_vat(self) -> None:
        """Normalise the VAT rate/category pair in place and check consistency.

        Enforces EN16931 BR-Z-09 (a zero-rated tax amount is 0) and BR-O-05/09
        (a supply outside the scope of tax has neither a tax amount nor a rate).

        This is an explicit method, not a SQLAlchemy ``@validates`` hook, for
        two reasons. Hooks are silently dropped on ``SQLModel(table=True)``
        classes — pydantic's ``__setattr__`` overwrites the instrumented value
        afterwards — and they fire once per attribute, so a contract switching
        from ``O`` back to ``S`` would trip on whichever of the two attributes
        ``save_from_dict`` happened to set first. Call this on write paths, as
        ``Contract.validate_pricing()`` already is.
        """
        self.VAT_rate = normalize_vat_rate(self.VAT_rate)
        self.VAT_category = normalize_tax_category(self.VAT_category)
        if self.VAT_category is not TaxCategory.standard and self.VAT_rate != 0:
            raise ValueError(f"VAT rate must be 0 for tax category '{self.VAT_category.value}', got {self.VAT_rate}")


class Contract(RpcMixin, VatCategoryMixin, SQLModel, table=True):
    """A contract defines the business conditions of a project"""

    __rpc_relationships__ = {
        "client": None,
        "projects": ("id", "title"),
        "invoices": ("id",),
        "charges": None,
        "bank_account": None,
        "payment_milestones": None,
    }
    __rpc_computed__ = ("unit_abbrev", "is_fixed_price", "has_milestones", "fixed_price_formatted", "status")

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = Field(
        description="Short description of the contract.",
        sa_column_kwargs={"unique": True},
    )
    client: Client = Relationship(back_populates="contracts", sa_relationship_kwargs={"lazy": "subquery"})
    signature_date: Optional[datetime.date] = Field(
        default=None,
        description="Date on which the contract was signed",
    )
    start_date: datetime.date = Field(
        description="Date from which the contract is valid",
    )
    end_date: Optional[datetime.date] = Field(
        description="Date until which the contract is valid",
        default=None,
    )
    # Contract n:1 Client
    client_id: Optional[int] = Field(
        default=None,
        foreign_key="client.id",
        ondelete="RESTRICT",
    )
    # The bank account this contract invoices from. Named when the contract is
    # agreed; invoices for the contract pay into it. None falls back to the
    # user's default account.
    bank_account_id: Optional[int] = Field(
        default=None,
        foreign_key="bankaccount.id",
        ondelete="SET NULL",
        description="Bank account to invoice from for this contract.",
    )
    bank_account: Optional["BankAccount"] = Relationship(
        back_populates="contracts",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    type: ContractType = Field(
        description="Whether the contract is time-based (rate per unit) or fixed-price. "
        "The authoritative discriminator: a contract is exactly one type.",
        sa_column=sqlalchemy.Column(
            sqlalchemy.Enum(ContractType),
            nullable=False,
            server_default=ContractType.time_based.value,
        ),
        default=ContractType.time_based,
    )
    rate: Optional[condecimal(decimal_places=2)] = Field(
        default=None,
        description="Rate of remuneration per billing unit. Set iff type is time_based.",
    )
    fixed_price: Optional[Decimal] = Field(
        default=None,
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=True),
        description="Total agreed price. Set iff type is fixed_price.",
    )
    is_completed: bool = Field(default=False, description="flag marking if contract has been completed")
    currency: str = Field(description="Currency code, e.g. EUR or USD")
    # No default: the rate depends on where the user operates, so every write
    # path states it (0 for a category other than standard).
    VAT_rate: Decimal = Field(
        description="VAT rate applied to the contractual rate, as a fraction (0.19 is 19%).",
    )
    VAT_category: TaxCategory = Field(
        description="Tax category of the supply. Determines the EN16931 category "
        "code on generated e-invoices. Must be paired with a zero VAT_rate for "
        "anything other than the standard category.",
        sa_column=sqlalchemy.Column(
            sqlalchemy.Enum(TaxCategory),
            nullable=False,
            # sqlalchemy.Enum persists member *names*, not values
            server_default=TaxCategory.standard.name,
        ),
        default=TaxCategory.standard,
    )
    unit: TimeUnit = Field(
        description="Unit of time tracked. The rate applies to this unit.",
        sa_column=sqlalchemy.Column(sqlalchemy.Enum(TimeUnit)),
        default=TimeUnit.hour,
    )
    units_per_workday: int = Field(
        description="How many units of time (e.g. hours) constitute a whole work day?",
        default=8,
    )
    volume: Optional[int] = Field(
        default=None,
        description="Number of units agreed on",
    )
    expected_units_per_week: Optional[float] = Field(
        default=None,
        description="Units of work (hours or days) expected per week: the pace at which a "
        "time-based contract is forecast to be billed. None when there is no expected pace.",
    )
    # No default of 31 days: a column default would also replace an explicit
    # None on insert, so a contract without a payment term could not be saved.
    term_of_payment: Optional[int] = Field(
        description="How many days after receipt of invoice this invoice is due. None when no term is agreed.",
        default=None,
    )
    billing_cycle: Cycle = Field(
        default=Cycle.monthly,
        sa_column=sqlalchemy.Column(sqlalchemy.Enum(Cycle), default=Cycle.monthly),
        description="How often is an invoice sent?",
    )
    projects: List["Project"] = Relationship(
        back_populates="contract",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )
    invoices: List["Invoice"] = Relationship(
        back_populates="contract",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )
    charges: List["ContractCharge"] = Relationship(
        back_populates="contract",
        sa_relationship_kwargs={
            "lazy": "subquery",
            "cascade": "all, delete-orphan",
            "order_by": "ContractCharge.position",
        },
    )
    payment_milestones: List["PaymentMilestone"] = Relationship(
        back_populates="contract",
        sa_relationship_kwargs={
            "lazy": "subquery",
            "cascade": "all, delete",
            "order_by": "PaymentMilestone.position",
        },
    )

    @property
    def is_fixed_price(self) -> bool:
        return self.type == ContractType.fixed_price

    @property
    def has_milestones(self) -> bool:
        return bool(self.payment_milestones)

    @property
    def fixed_price_formatted(self) -> str:
        if self.fixed_price is None:
            return ""
        return fmt_currency(self.fixed_price, self.currency)

    @property
    def unit_abbrev(self) -> str:
        """Short display label for the billing unit, e.g. 'h' or 'd'."""
        if self.is_fixed_price and self.rate is None:
            return ""
        return self.unit.abbrev

    @property
    def agreed_value(self) -> Optional[Decimal]:
        """Net amount the client has agreed to pay in full: the fixed price, or volume × rate.

        None for an open-ended contract, which has no total.
        """
        if self.is_fixed_price:
            return self.fixed_price
        if self.volume and self.rate:
            return Decimal(self.volume) * Decimal(self.rate)
        return None

    @property
    def unit_duration(self) -> datetime.timedelta:
        """Real-world duration of one contractual billing unit.

        For ``unit=hour`` this is 1 hour. For ``unit=day`` it is
        ``units_per_workday`` hours — a contractual "day" is a *work* day,
        not a calendar day.  Used by ``invoicing.generate_invoice`` to
        convert tracked time to billable quantity.
        """
        if self.is_fixed_price:
            raise ValueError("unit_duration is not applicable to fixed-price contracts")
        if self.unit == TimeUnit.hour:
            return datetime.timedelta(hours=1)
        if self.unit == TimeUnit.day:
            return datetime.timedelta(hours=self.units_per_workday)
        raise ValueError(f"Unsupported contract unit: {self.unit}")

    def pipeline_stage(self) -> Optional[str]:
        """ "Lead" or "Offer" while none of the contract's projects is past that stage on the project board.

        Until then the client has not agreed to the contract, whatever its dates say.
        """
        stages = {p.board_stage() for p in self.projects}
        if stages and stages <= {"Lead", "Offer"}:
            return "Offer" if "Offer" in stages else "Lead"
        return None

    @property
    def status(self) -> str:
        """The contract's status as the contract list shows it.

        Lead or Offer until the client agrees, then Upcoming, Active or
        Completed by its dates, and Completed once marked so.
        """
        if self.is_completed:
            return "Completed"
        stage = self.pipeline_stage()
        if stage:
            return stage
        today = datetime.date.today()
        if self.start_date > today:
            return "Upcoming"
        if self.end_date and self.end_date < today:
            return "Completed"
        return "Active"

    def is_active(self) -> bool:
        """Whether the contract is agreed and running."""
        return self.status == "Active"

    def billable_vat_rate(self) -> Decimal:
        """The VAT rate to invoice, as a fraction (0.19 is 19%).

        Every write path stores the rate as a fraction (``validate_vat``), so a
        stored rate outside 0–1 is bad data. It is refused rather than rescaled:
        guessing which percentage was meant would bill the wrong tax.
        """
        rate = Decimal(str(self.VAT_rate))
        if not Decimal("0") <= rate <= Decimal("1"):
            percent = f"{(rate * 100).normalize():f}"
            raise ValueError(f"The VAT rate of contract “{self.title}” is {percent}%. Correct it, then create the invoice.")
        return rate

    def validate_currency(self) -> None:
        """Normalise the currency code in place and reject an unsupported one.

        Explicit, like ``validate_pricing``, for the same reason: pydantic
        validators do not run on ``SQLModel(table=True)`` classes.
        """
        from .currency import validate_currency_code

        self.currency = validate_currency_code(self.currency)

    def validate_pricing(self) -> None:
        """Enforce that the contract's pricing matches its ``type``.

        ``type`` is the single source of truth. This requires the value
        column for that type and **clears the other column**, so an
        ambiguous row (both ``rate`` and ``fixed_price`` set) can never be
        persisted. Raises ``ValueError`` if the required value is missing.

        Called on every write path (intent save + document-import commit)
        because pydantic-v1 ``@validator`` hooks do not run on
        ``SQLModel(table=True)`` classes.
        """
        if self.type == ContractType.fixed_price:
            if not (self.fixed_price is not None and self.fixed_price > 0):
                raise ValueError("A fixed-price contract needs a fixed price.")
            self.rate = None
            # Without a rate, an expected pace cannot be priced.
            self.expected_units_per_week = None
        else:
            if not (self.rate is not None and self.rate > 0):
                raise ValueError("A time-based contract needs a rate.")
            self.fixed_price = None

    def validate_workload(self) -> None:
        """Require what a running time-based contract's revenue is forecast from.

        That is its volume or, without one, the expected workload per week:
        an open-ended contract has nothing else to estimate from. 0 says that
        no regular work is expected, as for on-call work. Explicit, like
        ``validate_pricing``, and called on the same write paths after it.
        """
        pace = self.expected_units_per_week
        if pace is not None and pace < 0:
            raise ValueError("The expected workload per week can't be negative.")
        if self.is_fixed_price or self.is_completed or self.volume or pace is not None:
            return
        raise ValueError(
            "A contract without a volume needs an expected workload: enter the hours or days "
            "you expect to bill per week, or 0 for on-call work."
        )

    def validate_charges(self) -> None:
        """Check the additional charges attached to this contract.

        Explicit rather than a pydantic validator, for the same reason as
        ``validate_pricing``. A ``per_unit`` charge scales with tracked
        time, so it is meaningless on a fixed-price contract, which has no
        billable units to scale by.
        """
        for charge in self.charges:
            if not (charge.description or "").strip():
                raise ValueError("An additional charge needs a description.")
            if charge.amount is None or Decimal(str(charge.amount)) <= 0:
                raise ValueError(f"Additional charge '{charge.description}' needs an amount greater than zero.")
            if charge.basis == ChargeBasis.per_unit and self.is_fixed_price:
                raise ValueError(
                    f"Additional charge '{charge.description}' is billed per unit, which a fixed-price contract does not have."
                )


class ContractCharge(RpcMixin, SQLModel, table=True):
    """An additional charge billed alongside a contract's primary price.

    Models the parts of a contract that the single ``rate`` /
    ``fixed_price`` column cannot express: a daily lump-sum expense
    allowance that accompanies the day rate, a flat handling fee on every
    invoice, or a one-off setup fee. Each charge becomes its own line on
    the generated invoice and inherits the contract's tax treatment.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    contract_id: Optional[int] = Field(default=None, foreign_key="contract.id", ondelete="CASCADE")
    contract: Optional[Contract] = Relationship(
        back_populates="charges",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    description: str = Field(description="What the charge is for, used as the invoice line description.")
    amount: Decimal = Field(
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=False),
        description="Price of one unit of this charge.",
    )
    basis: ChargeBasis = Field(
        description="How the charge is quantified: scaling with the billed time "
        "quantity, repeated on every invoice, or billed once per contract.",
        sa_column=sqlalchemy.Column(
            sqlalchemy.Enum(ChargeBasis),
            nullable=False,
            server_default=ChargeBasis.per_unit.name,
        ),
        default=ChargeBasis.per_unit,
    )
    unit: Optional[str] = Field(
        default=None,
        description="Display unit for the invoice line. When unset it falls back "
        "to the contract unit for per-unit charges and 'flat' otherwise.",
    )
    position: int = Field(default=0, description="Sort order of the charge among the invoice lines.")
    is_active: bool = Field(default=True, description="Whether the charge is applied to new invoices.")

    def effective_unit(self, contract: "Contract") -> str:
        """Invoice-line unit for this charge, resolved against its contract."""
        if self.unit:
            return self.unit
        if self.basis == ChargeBasis.per_unit:
            return contract.unit.value
        return "flat"


class PaymentMilestone(RpcMixin, SQLModel, table=True):
    """A payment milestone defines one instalment in a contract's payment schedule.

    Used for deposit/final invoice workflows (Abschlagsrechnung / Schlussrechnung).
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    contract_id: int = Field(foreign_key="contract.id", ondelete="CASCADE")
    title: str = Field(description="e.g. 'Upon commissioning', 'On delivery'")
    percentage: Optional[Decimal] = Field(
        default=None,
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(5, 2), nullable=True),
        description="Milestone as a percentage of the contract total (e.g. 50).",
    )
    amount: Optional[Decimal] = Field(
        default=None,
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=True),
        description="Milestone as an absolute amount (alternative to percentage).",
    )
    position: int = Field(default=0, description="Ordering position.")
    invoiced: bool = Field(
        default=False,
        description="Whether a deposit invoice has been created for this milestone.",
    )

    contract: "Contract" = Relationship(
        back_populates="payment_milestones",
        sa_relationship_kwargs={"lazy": "subquery"},
    )


class Project(RpcMixin, SQLModel, table=True):
    """A project is a group of contract work for a client."""

    __rpc_relationships__ = ("contract",)
    __rpc_computed__ = ("is_fixed_price", "is_settled")

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = Field(
        description="A short, unique title",
        sa_column_kwargs={"unique": True},
    )
    description: str = Field(
        description="A longer description of the project",
    )
    tag: str = Field(
        description="A unique tag, starting with a # symbol",
        sa_column_kwargs={"unique": True},
    )
    start_date: datetime.date = Field(description="Project start date")
    end_date: Optional[datetime.date] = Field(default=None, description="Project end date (None = open-ended)")
    is_completed: bool = Field(default=False, description="marks if the project is completed")
    stage: Optional[str] = Field(
        default=None,
        description="Explicit pipeline stage override: Lead, Offer, Upcoming, Active, or Completed. "
        "When set, takes precedence over the date-derived status.",
    )
    # Project n:1 Contract
    contract_id: int = Field(foreign_key="contract.id", ondelete="RESTRICT")
    contract: Contract = Relationship(
        back_populates="projects",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    # Project 1:n Timesheet
    timesheets: List["Timesheet"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )
    # Project 1:n Invoice
    invoices: List["Invoice"] = Relationship(
        back_populates="project",
        sa_relationship_kwargs={"lazy": "subquery", "passive_deletes": "all"},
    )

    def __repr__(self):
        return f"Project(id={self.id}, title={self.title}, tag={self.tag})"

    # PROPERTIES
    @property
    def is_fixed_price(self) -> bool:
        return self.contract is not None and self.contract.is_fixed_price

    @property
    def final_invoice(self) -> Optional["Invoice"]:
        """The final invoice that settles this project, if any.

        A cancelled final invoice settles nothing, so it does not count.
        """
        return next((inv for inv in self.invoices if inv.is_final_invoice and not inv.cancelled), None)

    @property
    def is_settled(self) -> bool:
        """Whether a final invoice settles the project. Only one may, or the contract is billed twice."""
        return self.final_invoice is not None

    @property
    def client(self) -> Optional[Client]:
        if self.contract:
            return self.contract.client
        else:
            return None

    # VALIDATORS
    @validator("tag")
    def validate_tag(cls, v):
        if not re.match(r"^#\S+$", v):
            raise ValueError("Tag must start with a # symbol and not contain any punctuation or whitespace.")
        return v

    def is_active(self) -> bool:
        """Whether the project is in the Active column of the project board."""
        return self.board_stage() == "Active"

    def board_stage(self, today: Optional[datetime.date] = None) -> str:
        """The project's column on the project board: the stage set by hand, else one read off its dates.

        Only the user completes a project, once nothing is left to do: the work
        is invoiced and paid in full. A project past its end date stays Active
        until then.

        Mirrors ``projectStatus`` in the UI.
        """
        if self.stage:
            return self.stage
        today = today or datetime.date.today()
        if self.is_completed:
            return "Completed"
        if self.start_date > today:
            return "Upcoming"
        return "Active"

    def is_committed(self, today: Optional[datetime.date] = None) -> bool:
        """Whether the client has agreed to the work and it is still to be done.

        True once the project has moved past Lead and Offer, until it is completed.
        """
        return self.board_stage(today) in ("Upcoming", "Active")


class TimeTrackingItem(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    # TimeTrackingItem n : 1 TimeSheet
    timesheet_id: Optional[int] = Field(default=None, foreign_key="timesheet.id", ondelete="CASCADE")
    timesheet: Optional["Timesheet"] = Relationship(back_populates="items")
    #
    begin: NaiveDatetime = Field(description="Start time of the time interval.")
    end: NaiveDatetime = Field(description="End time of the time interval.")
    duration: datetime.timedelta = Field(description="Duration of the time interval.")
    title: str = Field(description="A short description of the time interval.")
    tag: str = Field(description="A short tag to identify the project the time interval belongs to.")
    description: Optional[str] = Field(description="A longer description of the time interval.")
    duration_only: bool = Field(
        default=False,
        description="An amount of time logged on a day: begin is midnight and carries no clock time.",
    )


class TimeTrackingSettings(SQLModel, table=True):
    """The user's calendar connection and running timer (at most one row).

    Kept in the user's own database, never in app.db, so that switching users
    can never surface one user's calendar events or timer to another.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    calendar_source: Optional[str] = Field(
        default=None,
        description="Where calendar events come from: 'system', 'ics' or 'demo'; None when no calendar is connected.",
    )
    calendar_id: Optional[str] = Field(default=None, description="Identifier of the connected system calendar.")
    calendar_name: Optional[str] = Field(default=None, description="Display name of the connected calendar or file.")
    timer_start: Optional[NaiveDatetime] = Field(
        default=None,
        description="When the running timer was started, in UTC; None when no timer is running.",
    )
    timer_tag: Optional[str] = Field(default=None, description="Project tag of the running timer.")
    timer_title: Optional[str] = Field(default=None, description="Title of the running timer.")


class Timesheet(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    date: datetime.date = Field(description="The date of creation of the timesheet")
    period_start: datetime.date = Field(description="The start date of the period covered by the timesheet.")
    period_end: datetime.date = Field(description="The end date of the period covered by the timesheet.")

    # Timesheet n:1 Project
    project_id: Optional[int] = Field(default=None, foreign_key="project.id", ondelete="RESTRICT")
    project: Project = Relationship(
        back_populates="timesheets",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    # invoice: "Invoice" = Relationship(back_populates="timesheet")
    # period: str
    comment: Optional[str] = Field(description="A comment on the timesheet.")
    items: List[TimeTrackingItem] = Relationship(
        back_populates="timesheet",
        sa_relationship_kwargs={
            "lazy": "subquery",
            "cascade": "all, delete",  # delete all items when deleting a timesheet
        },
    )

    rendered: bool = Field(
        default=False,
        description="Whether the Timesheet has been rendered as a PDF.",
    )

    # Timesheet n:1 Invoice
    invoice_id: Optional[int] = Field(default=None, foreign_key="invoice.id", ondelete="CASCADE")
    invoice: Optional["Invoice"] = Relationship(
        back_populates="timesheets",
        sa_relationship_kwargs={"lazy": "subquery"},
    )

    # class Config:
    #     arbitrary_types_allowed = True

    def __repr__(self):
        return (
            f"Timesheet(id={self.id}, tag={self.project.tag}, period_start={self.period_start}, period_end={self.period_end})"
        )

    @property
    def prefix(self) -> str:
        return f"{self.project.tag[1:]}-{self.period_start.strftime('%Y-%m-%d')}-{self.period_end.strftime('%Y-%m-%d')}"

    @property
    def total(self) -> datetime.timedelta:
        """Sum of time in timesheet."""
        total_time = self.table["duration"].sum()
        return total_time

    @property
    def table(self) -> pandas.DataFrame:
        """items as DataFrame"""
        return to_dataframe(self.items)

    @property
    def empty(self) -> bool:
        return len(self.items) == 0


# Invoices round half-up (commercial rounding): money to the cent, billed
# quantities to two decimals. Every amount the model hands out is already
# rounded, so the lines of a document add up to its totals, and the PDF, the
# app and the e-invoice XML all show the same figures.

CENT = Decimal("0.01")


def round_money(value) -> Decimal:
    """``value`` rounded half-up to the cent: 3.125 becomes 3.13."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def round_quantity(value) -> Decimal:
    """A billed quantity rounded half-up to two decimals: 1.3333… hours become 1.33."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class VatBreakdown(NamedTuple):
    """The VAT of the invoice lines that share a tax category and rate (EN16931 BG-23)."""

    category: TaxCategory
    rate: Decimal  # a fraction, e.g. 0.19
    taxable_amount: Decimal  # the sum of the line subtotals
    tax_amount: Decimal  # taxable_amount × rate, rounded to the cent


class Invoice(RpcMixin, SQLModel, table=True):
    """An invoice, payment reminder, deposit invoice, or final invoice.

    All document types reuse the same table (manual STI) with
    ``document_type`` as the discriminator:

    - ``"invoice"``  — regular invoice
    - ``"reminder"`` — payment reminder (linked via ``reminder_for_id``)
    - ``"deposit"``  — deposit / advance payment invoice (Abschlagsrechnung)
    - ``"final"``    — final settlement invoice (Schlussrechnung),
                       deducts prior deposits (linked via ``deposit_for_id``)
    """

    __rpc_relationships__ = {
        "contract": None,
        # Only what the invoice list shows: a full dump would compute whether the
        # project is settled from its invoices, which are not loaded with an invoice.
        "project": ("id", "title"),
        "items": None,
        "milestone": ("id", "title"),
        "deposits": None,
    }
    __rpc_computed__ = (
        "sum",
        "VAT_total",
        "is_outside_scope",
        "total",
        "due_date",
        "effective_due_date",
        "revenue_date",
        "status",
        "file_name",
        "sum_formatted",
        "vat_total_formatted",
        "total_formatted",
        "currency",
        "pdf_path",
        "is_reminder",
        "is_deposit",
        "is_final_invoice",
        "reminder_chain_head_id",
        "deposit_chain_head_id",
        "has_timesheet",
        "timesheet_pdf_path",
        "remaining_balance",
        "remaining_balance_formatted",
        "deposits_deducted_formatted",
        "deposit_deductions",
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    number: Optional[str] = Field(description="The invoice number. Auto-generated.")
    date: datetime.date = Field(
        description="The date of the invoice",
    )

    # -- Document type discriminator (manual STI) --------------------------

    document_type: str = Field(
        default="invoice",
        description="Discriminator: 'invoice', 'reminder', 'deposit', or 'final'.",
        schema_extra={"enum": ["invoice", "reminder", "deposit", "final"]},
    )

    # -- Reminder-specific fields (NULL for regular invoices) --------------

    reminder_for_id: Optional[int] = Field(
        default=None,
        foreign_key="invoice.id",
        description="FK to the predecessor invoice/reminder in a reminder chain.",
    )
    reminder_level: int = Field(
        default=0,
        description="0 = original invoice, 1 = 1st reminder, 2 = 2nd, etc.",
    )
    reminder_fee: Optional[Decimal] = Field(
        default=None,
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=True),
        description="Optional surcharge added on this reminder.",
    )
    reminder_due_date: Optional[datetime.date] = Field(
        default=None,
        description="New payment deadline set by this reminder.",
    )

    # -- Deposit/final invoice fields (NULL for regular invoices) ----------

    deposit_for_id: Optional[int] = Field(
        default=None,
        foreign_key="invoice.id",
        description="FK to the final invoice this deposit belongs to.",
    )
    milestone_id: Optional[int] = Field(
        default=None,
        foreign_key="paymentmilestone.id",
        description="FK to the PaymentMilestone this deposit invoice covers.",
    )

    # -- Relationships -----------------------------------------------------

    # Invoice n:1 Contract
    contract_id: Optional[int] = Field(default=None, foreign_key="contract.id", ondelete="RESTRICT")
    contract: Contract = Relationship(
        back_populates="invoices",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    # Invoice n:1 Project
    project_id: Optional[int] = Field(default=None, foreign_key="project.id", ondelete="RESTRICT")
    project: Project = Relationship(
        back_populates="invoices",
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    # Invoice 1:n Timesheet
    timesheets: List[Timesheet] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={
            "lazy": "subquery",
            "cascade": "all, delete",
        },
    )

    # Self-referencing: reminder chain
    reminder_for: Optional["Invoice"] = Relationship(
        back_populates="reminders",
        sa_relationship_kwargs={
            "remote_side": "Invoice.id",
            "foreign_keys": "[Invoice.reminder_for_id]",
            "lazy": "subquery",
        },
    )
    reminders: List["Invoice"] = Relationship(
        back_populates="reminder_for",
        sa_relationship_kwargs={
            "foreign_keys": "[Invoice.reminder_for_id]",
            "lazy": "subquery",
        },
    )

    # Self-referencing: deposit chain
    deposit_for: Optional["Invoice"] = Relationship(
        back_populates="deposits",
        sa_relationship_kwargs={
            "remote_side": "Invoice.id",
            "foreign_keys": "[Invoice.deposit_for_id]",
            "lazy": "subquery",
        },
    )
    deposits: List["Invoice"] = Relationship(
        back_populates="deposit_for",
        sa_relationship_kwargs={
            "foreign_keys": "[Invoice.deposit_for_id]",
            "lazy": "subquery",
        },
    )

    milestone: Optional["PaymentMilestone"] = Relationship(
        sa_relationship_kwargs={"lazy": "subquery"},
    )

    # -- Status flags ------------------------------------------------------

    sent: Optional[bool] = Field(default=False)
    sent_date: Optional[datetime.date] = Field(
        default=None,
        description="The date the invoice was sent to the client.",
    )
    paid: Optional[bool] = Field(default=False)
    paid_date: Optional[datetime.date] = Field(
        default=None,
        description="The date the payment was received. Revenue counts on this date (cash basis).",
    )
    cancelled: Optional[bool] = Field(
        default=False,
        description="If the invoice has been cancelled, e.g. because it was incorrect.",
    )
    items: List["InvoiceItem"] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={
            "lazy": "subquery",
            "cascade": "all, delete",
        },
    )
    rendered: bool = Field(
        default=False,
        description="Whether the invoice has been rendered as a PDF.",
    )
    notes: Optional[str] = Field(
        default=None,
        description="Custom closing text. When None, the language default is used.",
    )

    def __repr__(self):
        return f"Invoice(id={self.id}, number={self.number}, date={self.date}, type={self.document_type})"

    def to_rpc_dict(self, _depth: int = 2) -> dict:
        # Each line formats its amounts in this invoice's currency. Lines loaded
        # through this invoice leave their reference back to it unloaded, and a
        # line can't load it once the session is closed, so set it here.
        for item in self.items:
            set_committed_value(item, "invoice", self)
        return super().to_rpc_dict(_depth)

    # -- Computed properties -----------------------------------------------

    @property
    def is_reminder(self) -> bool:
        return self.document_type == "reminder"

    @property
    def is_deposit(self) -> bool:
        return self.document_type == "deposit"

    @property
    def is_final_invoice(self) -> bool:
        return self.document_type == "final"

    @property
    def sum(self) -> Decimal:
        """Net amount: the sum of the line subtotals, each rounded to the cent."""
        return sum((item.subtotal for item in self.items), Decimal("0.00"))

    @property
    def vat_breakdown(self) -> List[VatBreakdown]:
        """VAT per tax category and rate, calculated on the summed line subtotals.

        This is the EN16931 calculation (BR-CO-17): VAT is rounded once per
        category and rate, not once per line.
        """
        taxable_amounts: dict[tuple[TaxCategory, Decimal], Decimal] = {}
        for item in self.items:
            key = (normalize_tax_category(item.VAT_category), Decimal(str(item.VAT_rate)))
            taxable_amounts[key] = taxable_amounts.get(key, Decimal("0.00")) + item.subtotal
        return [
            VatBreakdown(category, rate, taxable_amount, round_money(taxable_amount * rate))
            for (category, rate), taxable_amount in taxable_amounts.items()
        ]

    @property
    def VAT_total(self) -> Decimal:
        """VAT of the invoice: the sum of its VAT breakdown."""
        return sum((entry.tax_amount for entry in self.vat_breakdown), Decimal("0.00"))

    @property
    def is_outside_scope(self) -> bool:
        """Whether this invoice is outside the scope of VAT (EN16931 category O).

        EN16931 BR-O-11/12 forbid mixing category O with any other category, so
        a single item is enough to characterise the whole invoice.
        """
        return any(normalize_tax_category(item.VAT_category) is TaxCategory.outside_scope for item in self.items)

    @property
    def total(self) -> Decimal:
        """Total invoiced amount: net sum plus VAT, plus the reminder fee if present."""
        total = self.sum + self.VAT_total
        if self.reminder_fee:
            total += round_money(self.reminder_fee)
        return total

    @property
    def due_date(self) -> Optional[datetime.date]:
        """Original due date derived from contract payment terms.

        A term of 0 days makes the invoice due on its date; a contract without
        a term gives no due date.
        """
        if self.contract and self.contract.term_of_payment is not None:
            return self.date + datetime.timedelta(days=self.contract.term_of_payment)
        return None

    @property
    def effective_due_date(self) -> Optional[datetime.date]:
        """The due date that applies: reminder_due_date if set, else contract-derived."""
        if self.reminder_due_date:
            return self.reminder_due_date
        return self.due_date

    @property
    def status(self) -> str:
        """Derived invoice status: draft, cancelled, paid, overdue, or sent."""
        if self.cancelled:
            return "cancelled"
        if self.paid:
            return "paid"
        if self.sent:
            due = self.effective_due_date
            if due and due < datetime.date.today():
                return "overdue"
            return "sent"
        return "draft"

    @property
    def is_issued(self) -> bool:
        """Whether the client has the invoice: it was sent, or it is paid.

        A draft is not invoiced yet. No revenue, tax or cash figure counts it,
        and the tracked time in its timesheet stays planned.
        """
        return bool(self.sent or self.paid)

    @property
    def is_counted(self) -> bool:
        """Whether revenue, tax and cash figures count the invoice.

        They count an issued invoice that is not cancelled. A reminder is
        left out: it repeats the invoice it chases, which is counted already.
        """
        return self.is_issued and not self.cancelled and not self.is_reminder

    @property
    def revenue_date(self) -> Optional[datetime.date]:
        """The date revenue, tax and cash figures place the invoice on.

        Tuttle uses cash-basis accounting (Zuflussprinzip, Ist-Versteuerung):
        a paid invoice counts when the money came in, an unpaid one on its
        invoice date. An invoice marked paid before payment dates were
        recorded falls back to its invoice date.
        """
        if self.paid and self.paid_date:
            return self.paid_date
        return self.date

    @property
    def reminder_chain_head_id(self) -> Optional[int]:
        """Walk reminder_for up to the root invoice and return its id.

        Uses the eagerly-loaded ``reminder_for`` relationship when available,
        but falls back to ``reminder_for_id`` to avoid DetachedInstanceError.
        """
        if not self.is_reminder:
            return self.id
        node = self
        visited: set[int] = set()
        while node.reminder_for_id and node.reminder_for_id not in visited:
            visited.add(node.id)
            try:
                parent = node.reminder_for
            except Exception:
                return node.reminder_for_id
            if parent is None:
                return node.reminder_for_id
            node = parent
        return node.id

    @property
    def deposit_chain_head_id(self) -> Optional[int]:
        """For a deposit invoice, return the final invoice id if linked, else None."""
        if self.is_deposit:
            return self.deposit_for_id
        if self.is_final_invoice:
            return self.id
        return None

    @property
    def reminder_chain_head(self) -> "Invoice":
        """The invoice a reminder chases, at the start of its chain; any other document is its own head.

        Needs the chain loaded: ``InvoicingDataSource`` loads it with every reminder.
        """
        node = self
        visited: set[int] = set()
        while node.is_reminder and node.reminder_for is not None and id(node) not in visited:
            visited.add(id(node))
            node = node.reminder_for
        return node

    @property
    def settlement(self) -> Optional["Invoice"]:
        """The final invoice whose settlement this document states, if any.

        That is a final invoice itself, and a reminder for one: the reminder
        restates the final's deductions and asks for its remaining balance.
        """
        head = self.reminder_chain_head
        return head if head.is_final_invoice else None

    @property
    def deposit_deductions(self) -> list:
        """The deposits a final invoice, or a reminder for one, deducts, as dicts for rendering.

        A cancelled deposit keeps its link to the final invoice, but the client does not owe it.
        """
        settlement = self.settlement
        if settlement is None:
            return []
        deductions = []
        for dep in settlement.deposits:
            if dep.cancelled:
                continue
            deductions.append(
                {
                    "invoice_number": dep.number,
                    "gross": dep.total,
                    "vat": dep.VAT_total,
                    "net": dep.sum,
                }
            )
        return deductions

    @property
    def remaining_balance(self) -> Decimal:
        """What the client still owes on this document: its total less the deposits it deducts.

        For a reminder of a final invoice that is the final's remaining balance plus the reminder fee.
        """
        deposit_gross = sum(d["gross"] for d in self.deposit_deductions)
        return Decimal(self.total - deposit_gross)

    @property
    def remaining_balance_formatted(self) -> str:
        currency = self.contract.currency if self.contract else "EUR"
        return fmt_currency(self.remaining_balance, currency)

    @property
    def deposits_deducted_formatted(self) -> str:
        """For a final invoice, or a reminder for one: formatted sum of the gross amounts it deducts."""
        if self.settlement is None:
            return ""
        currency = self.contract.currency if self.contract else "EUR"
        deducted = sum(d["gross"] for d in self.deposit_deductions)
        return fmt_currency(deducted, currency)

    @property
    def client(self):
        return self.contract.client

    @property
    def prefix(self):
        """A string that can be used as the prefix of a file name, or a folder name."""
        client_suffix = ""
        if self.client:
            client_suffix = "-".join(self.client.name.lower().split())
        safe_number = self.number.replace("/", "-")
        base = f"{safe_number}-{client_suffix}"
        if self.is_reminder:
            return f"{base}-M{self.reminder_level}"
        if self.is_deposit:
            return f"{base}-deposit"
        if self.is_final_invoice:
            return f"{base}-final"
        return base

    @property
    def file_name(self):
        """A string that can be used as a file name."""
        return f"{self.prefix}.pdf"

    @property
    def sum_formatted(self) -> str:
        currency = self.contract.currency if self.contract else "EUR"
        return fmt_currency(self.sum, currency)

    @property
    def vat_total_formatted(self) -> str:
        currency = self.contract.currency if self.contract else "EUR"
        return fmt_currency(self.VAT_total, currency)

    @property
    def total_formatted(self) -> str:
        currency = self.contract.currency if self.contract else "EUR"
        return fmt_currency(self.total, currency)

    @property
    def currency(self) -> str:
        return self.contract.currency if self.contract else "EUR"

    @property
    def pdf_path(self) -> Optional[str]:
        if not self.rendered:
            return None
        p = get_data_dir() / "Invoices" / self.file_name
        return str(p) if p.exists() else None

    @property
    def has_timesheet(self) -> bool:
        """True iff the invoice was created from time-tracking data."""
        return bool(self.timesheets)

    @property
    def timesheet_pdf_path(self) -> Optional[str]:
        """Filesystem path of the timesheet PDF, if it has been rendered."""
        if not self.timesheets:
            return None
        ts = self.timesheets[0]
        if not ts.rendered:
            return None
        p = get_data_dir() / "Timesheets" / f"{ts.prefix}.pdf"
        return str(p) if p.exists() else None


class InvoiceItem(RpcMixin, VatCategoryMixin, SQLModel, table=True):
    __rpc_computed__ = ("subtotal", "subtotal_formatted", "unit_price_formatted", "quantity_formatted")

    id: Optional[int] = Field(default=None, primary_key=True)
    # date and time
    start_date: Optional[datetime.date] = Field(default=None, description="Start date of the invoice item.")
    end_date: Optional[datetime.date] = Field(default=None, description="End date of the invoice item.")
    #
    quantity: float = Field(
        description="Number of units billed. For fixed-price / lump-sum items, use 1.",
    )
    unit: str = Field(
        description="Billing unit: 'hour', 'day', or 'fixed_price'. Use 'fixed_price' for lump-sum / flat-rate items.",
    )
    unit_price: Decimal = Field(
        description="Price per unit. For fixed-price items this equals the total amount.",
    )
    description: str = Field(
        description="Description of the service or deliverable.",
    )
    VAT_rate: Decimal = Field(
        description="VAT rate as a decimal fraction, e.g. 0.19 for 19%%.",
    )
    VAT_category: TaxCategory = Field(
        description="Tax category, snapshotted from the contract at invoice "
        "creation so that later contract edits cannot alter an issued invoice.",
        sa_column=sqlalchemy.Column(
            sqlalchemy.Enum(TaxCategory),
            nullable=False,
            server_default=TaxCategory.standard.name,
        ),
        default=TaxCategory.standard,
    )
    # Provenance: set when the line came from a ContractCharge rather than
    # from tracked time. A ``once`` charge is recognised as already billed by
    # looking for an earlier item carrying its id.
    contract_charge_id: Optional[int] = Field(
        default=None,
        foreign_key="contractcharge.id",
        ondelete="SET NULL",
        description="The contract charge this line was generated from, if any.",
    )
    # Assigning the object rather than the raw id lets the FK resolve on flush,
    # which matters when the charge itself is not yet persisted.
    contract_charge: Optional[ContractCharge] = Relationship(
        sa_relationship_kwargs={"lazy": "subquery"},
    )
    # invoice
    invoice_id: Optional[int] = Field(default=None, foreign_key="invoice.id", ondelete="CASCADE")
    invoice: Invoice = Relationship(
        back_populates="items",
        sa_relationship_kwargs={"lazy": "subquery"},
    )

    @property
    def subtotal(self) -> Decimal:
        """Net amount of the line: quantity × unit price, rounded half-up to the cent."""
        return round_money(Decimal(str(self.quantity)) * Decimal(str(self.unit_price)))

    @property
    def currency(self) -> str:
        """The currency of the invoice this line is on; EUR for a line on none."""
        return self.invoice.currency if self.invoice is not None else "EUR"

    @property
    def subtotal_formatted(self) -> str:
        return fmt_currency(self.subtotal, self.currency)

    @property
    def unit_price_formatted(self) -> str:
        return fmt_currency(self.unit_price, self.currency)

    @property
    def quantity_formatted(self) -> str:
        """The quantity as invoices show it, with up to two decimals: "8", "0.5", "1.33"."""
        return fmt_quantity(round_quantity(self.quantity))

    @property
    def VAT(self) -> Decimal:
        """This line's share of the VAT, not rounded: the invoice rounds VAT once
        per tax category and rate (see ``Invoice.vat_breakdown``)."""
        return self.subtotal * Decimal(str(self.VAT_rate))


# class Payment(SQLModel, table=True):
#     id: Optional[int] = Field(default=None, primary_key=True)
#     # invoice: Invoice = Relationship(back_populates="payment")


class InvoiceNote(RpcMixin, SQLModel, table=True):
    """A reusable note that can be attached to invoices as closing text."""

    id: Optional[int] = Field(default=None, primary_key=True)
    text: str = Field(description="The note text content.")
    created_at: NaiveDatetime = Field(
        default_factory=datetime.datetime.now,
        description="When this note was saved.",
    )


class FinancialGoal(SQLModel, table=True):
    """A financial target the freelancer wants to reach."""

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = Field(description="Short description of the goal, e.g. 'Yearly revenue'.")
    target_amount: Decimal = Field(
        description="Target amount in the user's currency.",
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=False),
    )
    target_date: datetime.date = Field(
        description="Date by which the goal should be reached.",
    )
    is_reached: bool = Field(
        default=False,
        description="Whether the goal has been reached.",
    )


class RecurringExpense(RpcMixin, SQLModel, table=True):
    """A regular operating expense that reduces the freelancer's spendable income.

    Examples: health insurance, professional liability insurance, accounting software.
    """

    __rpc_computed__ = ("status",)

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = Field(description="Short label, e.g. 'Health Insurance'.")
    amount: Decimal = Field(
        description="Amount per period in the given currency.",
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=False),
    )
    currency: str = Field(default="EUR", description="ISO 4217 currency code.")
    period: Cycle = Field(
        sa_column=sqlalchemy.Column(sqlalchemy.Enum(Cycle), nullable=False),
        description=(
            "How often this expense recurs. For a dynamic expense there is no "
            "recurrence — the rate is charged monthly — so this carries the basis "
            "``min_base`` and ``max_base`` are entered on instead."
        ),
    )
    category: str = Field(
        default="operating",
        description="Category tag: 'insurance', 'health', 'pension', 'operating', 'professional', 'other'.",
    )
    rate: Optional[Decimal] = Field(
        default=None,
        description=(
            "Percentage of income, for expenses that scale with earnings "
            "(health insurance, pension). When set, the expense is dynamic and "
            "``amount`` is ignored."
        ),
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(6, 3), nullable=True),
    )
    tax_deductible: bool = Field(
        default=False,
        description=(
            "Whether the expense reduces taxable income. Deductible expenses are "
            "charged on the taxable profit; the rest come out of post-tax money."
        ),
    )
    min_base: Optional[Decimal] = Field(
        default=None,
        description=(
            "Floor on the income the rate is charged on — the German Mindestbemessungs"
            "grundlage, a minimum assumed income. On the basis given by ``period``."
        ),
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=True),
    )
    max_base: Optional[Decimal] = Field(
        default=None,
        description=(
            "Ceiling on the income the rate is charged on — the German Beitragsbemessungs"
            "grenze. Income above it is free of the contribution, so the expense tops out "
            "at ``max_base * rate``. On the basis given by ``period``."
        ),
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=True),
    )
    start_date: Optional[datetime.date] = Field(
        default=None,
        description="First day the expense is charged. None means it has always been.",
    )
    end_date: Optional[datetime.date] = Field(
        default=None,
        description="Last day the expense is charged. None means it goes on.",
    )

    @property
    def status(self) -> str:
        """Upcoming, Active or Ended, by today's date."""
        return self.status_on(datetime.date.today())

    def status_on(self, day: datetime.date) -> str:
        """Upcoming, Active or Ended, by its dates."""
        if self.start_date and self.start_date > day:
            return "Upcoming"
        if self.end_date and self.end_date < day:
            return "Ended"
        return "Active"

    def months_active(self, start: datetime.date, end: datetime.date) -> Decimal:
        """How many months between *start* and *end*, both included, the expense is charged.

        A month it covers only in part counts pro rata by day, so an expense and
        the one that replaces it add up to one month.
        """
        first = max(start, self.start_date or start)
        last = min(end, self.end_date or end)
        if first > last:
            return Decimal(0)
        after = last + datetime.timedelta(days=1)
        months = (after.year - first.year) * 12 + after.month - first.month
        return months + _share_of_month_before(after) - _share_of_month_before(first)

    def validate_dates(self) -> None:
        """Reject an expense that ends before it starts. Raises ``ValueError`` with a message for the user."""
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("The end date is before the start date. Choose a later end date, or leave it empty.")


class TaxPrepayment(RpcMixin, SQLModel, table=True):
    """One payment towards a year's income tax, made before that year's tax is assessed.

    In Germany, one line of the notice that sets the Einkommensteuer-Vorauszahlungen.
    """

    id: Optional[int] = Field(default=None, primary_key=True)
    tax_year: int = Field(
        description="The year whose income tax it is paid towards. The last payment for a year can be due in the next one.",
    )
    due_date: datetime.date = Field(description="The day the payment is due.")
    amount: Decimal = Field(
        description="Amount due on that day, in the given currency.",
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=False),
    )
    currency: str = Field(default="EUR", description="ISO 4217 currency code.")

    def validate_payment(self) -> None:
        """Reject an impossible amount and a due date far from the tax year. Raises ``ValueError`` with a message for the user."""
        if self.amount < 0:
            raise ValueError("A prepayment cannot be negative. Enter 0 if nothing is due on that date.")
        if self.amount >= 10**10:  # what the column holds
            raise ValueError("A prepayment cannot have more than 10 digits before the decimal point. Check the amount.")
        if not self.tax_year <= self.due_date.year <= self.tax_year + 2:
            raise ValueError(
                f"{self.due_date.year} is not a year in which tax for {self.tax_year} is prepaid. "
                f"Enter a due date between {self.tax_year} and {self.tax_year + 2}."
            )


class SalaryTarget(SQLModel, table=True):
    """What the user decided to pay themselves each month, after tax (at most one row).

    A decision, not an estimate: there is no row until the user sets a salary.
    """

    id: int = Field(default=1, primary_key=True, description="Always 1, so that there is only one.")
    amount: Decimal = Field(
        description="Amount per month, in the given currency.",
        sa_column=sqlalchemy.Column(sqlalchemy.Numeric(12, 2), nullable=False),
    )
    currency: str = Field(default="EUR", description="ISO 4217 currency code.")

    def validate_amount(self) -> None:
        """Reject an amount that is no salary. Raises ``ValueError`` with a message for the user."""
        if self.amount <= 0:
            raise ValueError("A salary must be more than 0. Choose a higher amount, or clear the salary.")
        if self.amount >= 10**10:  # what the column holds
            raise ValueError("A salary cannot have more than 10 digits before the decimal point. Choose a lower amount.")


def _share_of_month_before(day: datetime.date) -> Decimal:
    """The part of *day*'s month that is over when *day* begins: 0 on the first."""
    return Decimal(day.day - 1) / calendar.monthrange(day.year, day.month)[1]


TASK_RULE_REPEAT_UNITS = ("week", "month")
TASK_RULE_OFFSET_UNITS = ("day", "week", "month")


class TaskRule(RpcMixin, SQLModel, table=True):
    """A rule the user composed that creates tasks.

    Either on a date, once or repeating ("every month from Nov 1"), or around
    something that happens to a contract, project, invoice or financial goal
    ("30 days before a contract ends", "when a project becomes an offer").
    """

    __rpc_computed__ = ("follows_state",)

    id: Optional[int] = Field(default=None, primary_key=True)
    title: str = Field(
        description="Title of the tasks it creates. May name placeholders such as {contract}, {date} or {period}.",
    )
    note: Optional[str] = Field(default=None, description="Shown under each task it creates.")
    kind: str = Field(default="date", description="date | event")
    # On a date
    start_date: Optional[datetime.date] = Field(
        default=None,
        description="The day of the first task; repeats count from it.",
    )
    every: int = Field(default=1, description="Repeat every this many units: every 3 months is quarterly.")
    unit: Optional[str] = Field(default=None, description="week | month, or None for a one-off task.")
    # When something happens
    event: Optional[str] = Field(
        default=None,
        description="A date on a record, such as 'contract.end', or a status it enters, such as 'project=Offer'. "
        "The events are listed in tuttle/tasks/rules.py.",
    )
    offset: int = Field(default=0, description="How long before or after the event, in offset units.")
    offset_unit: str = Field(default="day", description="day | week | month")
    before: bool = Field(default=False, description="Whether the task comes before the event rather than after it.")
    client_id: Optional[int] = Field(
        default=None,
        foreign_key="client.id",
        ondelete="CASCADE",
        description="Only for this client's contracts, projects and invoices. None means every client.",
    )
    paused: bool = Field(default=False)
    created_at: NaiveDatetime = Field(
        default_factory=datetime.datetime.now,
        description="Contract and project dates before this day are left alone, and so are dates the rule has passed.",
    )

    @property
    def follows_state(self) -> bool:
        """Whether the rule follows a status change (a project becoming an offer) rather than a date."""
        return self.kind == "event" and "=" in (self.event or "")

    def validate_rule(self) -> None:
        """Reject a rule that cannot create tasks. Raises ``ValueError`` with a message for the user."""
        self.title = (self.title or "").strip()
        self.note = (self.note or "").strip() or None
        if not self.title:
            raise ValueError("Give the task a title.")
        if self.kind == "date":
            if self.start_date is None:
                raise ValueError("Choose the date of the task.")
            if self.unit is not None and self.unit not in TASK_RULE_REPEAT_UNITS:
                raise ValueError("Choose how often the task repeats.")
            if self.every < 1:
                raise ValueError("Repeat the task at least once per period.")
            self.event = None
            self.client_id = None
        elif self.kind == "event":
            if not self.event:
                raise ValueError("Choose what the task follows, such as a contract ending.")
            if self.offset_unit not in TASK_RULE_OFFSET_UNITS:
                raise ValueError("Choose days, weeks or months.")
            if self.offset < 0:
                raise ValueError(f"Enter how many {self.offset_unit}s before or after, as 0 or more.")
            if self.offset == 0:
                self.before = False
            if self.before and self.follows_state:
                raise ValueError("Tuttle learns of this only once it has happened. Choose a time after it.")
            self.start_date = None
            self.unit = None
        else:
            raise ValueError("Choose whether the task comes on a date or when something happens.")


class Task(RpcMixin, SQLModel, table=True):
    """A user-facing action item (tutorial step or business task)."""

    id: Optional[int] = Field(default=None, primary_key=True)
    key: str = Field(
        description="Idempotency key, e.g. 'tutorial:first_contact'",
        sa_column_kwargs={"unique": True},
    )
    title: str
    description: Optional[str] = Field(default=None)
    status: str = Field(
        default="pending",
        description="pending | done | dismissed",
    )
    created_at: NaiveDatetime = Field(default_factory=datetime.datetime.now)
    rule_id: Optional[int] = Field(
        default=None,
        foreign_key="taskrule.id",
        ondelete="CASCADE",
        description="The rule that created this task, if any.",
    )
    due_date: Optional[datetime.date] = Field(
        default=None,
        description="The date the task is about: the event's date, or the day a scheduled task falls on.",
    )
    subject_type: Optional[str] = Field(default=None, description="contract | project | invoice | goal")
    subject_id: Optional[int] = Field(default=None, description="Id of the contract, project, invoice or goal.")


class TaskRuleNotice(SQLModel, table=True):
    """The day a task rule first saw a state hold, such as a project becoming an offer.

    State changes carry no date of their own, so the rule counts from this day.
    """

    __table_args__ = (sqlalchemy.UniqueConstraint("rule_id", "subject_id"),)

    id: Optional[int] = Field(default=None, primary_key=True)
    rule_id: int = Field(foreign_key="taskrule.id", ondelete="CASCADE")
    subject_id: int = Field(description="Id of the contract, project or invoice.")
    noticed_on: datetime.date
    already: bool = Field(
        default=False,
        description="The state already held when the rule was made or resumed, so it gets no task.",
    )
