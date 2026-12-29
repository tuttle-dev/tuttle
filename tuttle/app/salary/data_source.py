"""Data-access layer for the Salary feature."""

from typing import List, Optional

import sqlmodel

from ...model import RecurringExpense, SalaryTarget
from ...storage.data_source import SQLModelDataSourceMixin
from ..core.intent_result import IntentResult, fails_with


class SalaryDataSource(SQLModelDataSourceMixin):
    """Reads and writes the recurring expenses and the salary the user set."""

    def __init__(self):
        super().__init__()

    @fails_with("Failed to load recurring expenses", append_exception=True)
    def get_all_expenses(self) -> IntentResult[List[RecurringExpense]]:
        expenses = self.query(RecurringExpense)
        return IntentResult(was_intent_successful=True, data=expenses)

    @fails_with("Failed to save recurring expense", append_exception=True)
    def save_expense(self, expense: RecurringExpense) -> IntentResult[RecurringExpense]:
        with self.create_session() as session:
            session.add(expense)
            session.commit()
            session.refresh(expense)
        return IntentResult(was_intent_successful=True, data=expense)

    @fails_with("Failed to delete recurring expense", append_exception=True)
    def delete_expense_by_id(self, expense_id: int) -> IntentResult:
        with self.create_session() as session:
            expense = session.exec(sqlmodel.select(RecurringExpense).where(RecurringExpense.id == expense_id)).one_or_none()
            if expense is None:
                return IntentResult(
                    was_intent_successful=False,
                    error_msg=f"Expense with id={expense_id} not found.",
                )
            session.delete(expense)
            session.commit()
        return IntentResult(was_intent_successful=True)

    def get_salary_target(self) -> Optional[SalaryTarget]:
        """The salary the user set, or ``None`` if they have not set one."""
        return self.query_the_only(SalaryTarget)

    @fails_with("Failed to save your salary", append_exception=True)
    def save_salary_target(self, target: SalaryTarget) -> IntentResult[SalaryTarget]:
        """Set the salary, replacing the one set before."""
        self.store(target)
        return IntentResult(was_intent_successful=True, data=target)

    @fails_with("Failed to clear your salary", append_exception=True)
    def delete_salary_target(self) -> IntentResult:
        """Forget the salary the user set, if there is one."""
        with self.create_session() as session:
            session.exec(sqlmodel.delete(SalaryTarget))
            session.commit()
        return IntentResult(was_intent_successful=True)
