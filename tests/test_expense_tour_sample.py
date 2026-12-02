"""Expense tour sample stays out of hub lists and blocks destructive writes."""
import inspect
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.dao.account_invoice import account_invoice_dao
from app.dao.expense_order import _apply_expense_order_hub_filters
from app.dao import order_template as order_template_dao_mod
from app.models.expense_order import ExpenseOrder
from app.services.expense_tour_sample import (
    TOUR_DESCRIPTION,
    TOUR_TEMPLATE_NAME,
    apply_expense_tour_template,
    reject_tour_sample_action,
    reject_tour_template_action,
)


def test_tour_sample_routes_registered() -> None:
    from app.main import app

    paths = app.openapi()["paths"]
    assert "/api/v1/expense-orders/tour-sample/" in paths
    assert "/api/v1/expense-orders/tour-sample/reset/" in paths


def test_hub_list_query_excludes_tour_sample() -> None:
    engine = create_engine("sqlite://")
    session = sessionmaker(bind=engine)()
    query = _apply_expense_order_hub_filters(session.query(ExpenseOrder), workspace_id=1)
    sql = str(query.statement.compile(dialect=engine.dialect))
    assert "is_tour_sample" in sql
    session.close()


def test_reject_tour_sample_action() -> None:
    sample = MagicMock()
    sample.is_tour_sample = True
    with pytest.raises(HTTPException) as exc:
        reject_tour_sample_action(sample, "Sample expense orders cannot be voided.")
    assert exc.value.status_code == 400

    real = MagicMock()
    real.is_tour_sample = False
    reject_tour_sample_action(real, "Sample expense orders cannot be voided.")


def test_template_description_is_stable() -> None:
    assert TOUR_DESCRIPTION == "Factory utilities — tour sample"


def test_account_invoice_list_query_excludes_tour_sample() -> None:
    engine = create_engine("sqlite://")
    session = sessionmaker(bind=engine)()
    query = account_invoice_dao._build_filtered_query(session, workspace_id=1)
    sql = str(query.statement.compile(dialect=engine.dialect))
    assert "is_tour_sample" in sql
    session.close()


def test_apply_template_rejects_non_sample() -> None:
    eo = MagicMock()
    eo.is_tour_sample = False
    db = MagicMock()
    with pytest.raises(HTTPException):
        apply_expense_tour_template(db, eo, user_id=1)


def test_template_list_query_excludes_tour_sample() -> None:
    src = inspect.getsource(order_template_dao_mod.OrderTemplateDAO.get_by_workspace)
    assert "is_tour_sample" in src


def test_reject_tour_template_action() -> None:
    sample = MagicMock()
    sample.is_tour_sample = True
    with pytest.raises(HTTPException) as exc:
        reject_tour_template_action(sample, "Tour expense templates cannot be edited.")
    assert exc.value.status_code == 400


def test_tour_template_name_stable() -> None:
    assert TOUR_TEMPLATE_NAME == "Factory utilities"


def test_clear_sample_zeros_paid_amount_before_revert(monkeypatch: pytest.MonkeyPatch) -> None:
    """A finished tour leaves a confirmed invoice with paid_amount. Reset must clear that or revert aborts."""
    from app.services import expense_tour_sample as mod

    invoice = SimpleNamespace(
        id=9,
        invoice_status="confirmed",
        paid_amount=Decimal("1900.00"),
        payment_status="paid",
    )
    eo = SimpleNamespace(id=3, workspace_id=1, invoice_id=9)
    paid_at_revert: dict[str, Decimal] = {}

    class _Query:
        def filter(self, *_args, **_kwargs):
            return self

        def delete(self, **_kwargs):
            return 0

        def all(self):
            return []

        def update(self, *_args, **_kwargs):
            return 0

    db = MagicMock()
    db.query.return_value = _Query()

    def _revert(*_args, **_kwargs):
        paid_at_revert["paid_amount"] = invoice.paid_amount
        invoice.invoice_status = "draft"
        return invoice

    monkeypatch.setattr(mod.account_invoice_dao, "get_by_id_and_workspace", lambda *_a, **_k: invoice)
    monkeypatch.setattr(mod.account_invoice_manager, "revert_to_draft", _revert)
    monkeypatch.setattr(mod.account_invoice_manager, "delete_invoice", lambda *_a, **_k: invoice)

    mod._clear_sample_children(db, eo, user_id=1)

    assert eo.invoice_id is None
    assert paid_at_revert["paid_amount"] == Decimal("0")
    assert invoice.payment_status == "unpaid"
