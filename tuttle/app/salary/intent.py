"""Business logic for the Salary feature."""

from pydantic import ValidationError

from ...fx import primary_currency, validate_currency_code
from ...model import Invoice, RecurringExpense
from ...tax_reserves import compute_effective_salary
from ..core.abstractions import Intent, SQLModelDataSourceMixin, coerce_dates, validation_error_message
from ..core.intent_result import IntentResult, fails_with
from ..core.operating_country import OperatingCountryMixin
from .data_source import SalaryDataSource


class SalaryIntent(OperatingCountryMixin, SQLModelDataSourceMixin, Intent):
    """Gathers and processes data for the Effective Salary view."""

    def __init__(self):
        SQLModelDataSourceMixin.__init__(self)
        self._data_source = SalaryDataSource()

    def _get_tax_currency(self, country: str) -> str:
        """The currency aggregates are shown in (settings, default: tax system)."""
        return primary_currency(country)

    @fails_with("Failed to compute effective salary", append_exception=True)
    def get_effective_salary(self) -> IntentResult:
        """Compute the effective salary range."""
        invoices = self.query(Invoice)
        expenses_result = self._data_source.get_all_expenses()
        expenses = expenses_result.data if expenses_result.was_intent_successful else []

        country = self._get_country()
        currency = self._get_tax_currency(country)

        salary = compute_effective_salary(
            invoices=invoices,
            expenses=expenses,
            country=country,
            currency=currency,
        )
        return IntentResult(
            was_intent_successful=True,
            data={
                "salary": salary,
                "currency": currency,
                "country": country,
                "country_supported": salary.tax_unavailable_reason is None,
            },
        )

    def get_expenses(self) -> IntentResult:
        """Return all recurring expenses."""
        return self._data_source.get_all_expenses()

    def save_expense(self, expense: RecurringExpense) -> IntentResult:
        """Persist a new or updated recurring expense."""
        try:
            expense.currency = validate_currency_code(expense.currency)
            expense.validate_dates()
        except ValueError as e:
            return IntentResult(
                was_intent_successful=False,
                error_msg=str(e),
                log_message=f"SalaryIntent.save_expense: {e}",
            )
        return self._data_source.save_expense(expense)

    def save_expense_from_dict(self, data: dict) -> IntentResult:
        """Create or update a recurring expense from a plain dict."""
        clean = {k: v for k, v in coerce_dates(dict(data)).items() if k != "id" and k in RecurringExpense.model_fields}
        expense = None
        if data.get("id"):
            result = self.get_expenses()
            if result.was_intent_successful and result.data:
                expense = next((e for e in result.data if e.id == data["id"]), None)
        stored = expense.model_dump() if expense else {}
        try:
            # Assigning to a table model checks nothing, so a malformed date would reach the database.
            validated = RecurringExpense.model_validate(stored | clean)
        except ValidationError as exc:
            return IntentResult(was_intent_successful=False, error_msg=validation_error_message(exc), exception=exc)
        if expense is None:
            return self.save_expense(validated)
        for k in clean:
            setattr(expense, k, getattr(validated, k))
        return self.save_expense(expense)

    def delete_expense(self, expense_id: int) -> IntentResult:
        """Remove a recurring expense by id."""
        return self._data_source.delete_expense_by_id(expense_id)

    def get_field_requirements(self) -> IntentResult:
        """Return field metadata derived from the RecurringExpense model schema."""
        fields = {}
        for name, field_info in RecurringExpense.model_fields.items():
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
