import pytest

from payables.extract import Invoice
from payables.policy import decide

ORDER = {"number": "PO-1", "vendor_id": "V1", "amount": 1000}
VENDOR = {"id": "V1", "name": "Test", "bank_account": "A-1"}


def invoice(**changes) -> Invoice:
    fields = {"invoice_number": "I-1", "po_number": "PO-1", "amount": 1000, "bank_account": "A-1"}
    return Invoice(**(fields | changes))


@pytest.mark.parametrize(
    ("changes", "action"),
    [
        ({}, "pay"),
        ({"amount": 1001}, "needs_approval"),
        ({"bank_account": "A-2"}, "block"),
        ({"amount": None}, "block"),
    ],
)
def test_one_change_at_a_time(changes, action):
    assert decide(invoice(**changes), ORDER, VENDOR, []).action == action


def test_already_paid_is_blocked():
    assert decide(invoice(), ORDER, VENDOR, [{"invoice_number": "I-1"}]).action == "block"


def test_large_payment_needs_a_person():
    order = ORDER | {"amount": 50_001}
    assert decide(invoice(amount=50_001), order, VENDOR, []).action == "needs_approval"


def test_unknown_order_is_blocked():
    assert decide(invoice(), None, None, []).action == "block"
