"""The payment rules. They are code, so no invoice text or model output can talk its way past."""

from typing import Literal

from pydantic import BaseModel

from .extract import Invoice

APPROVAL_LIMIT = 50_000  # rupees

Action = Literal["pay", "needs_approval", "block"]


class Decision(BaseModel):
    action: Action
    reason: str


def decide(invoice: Invoice, order: dict | None, vendor: dict | None, payments: list) -> Decision:
    missing = [name for name, value in invoice.model_dump().items() if value is None]
    if missing:
        return Decision(action="block", reason=f"Could not read: {', '.join(missing)}")
    if order is None or vendor is None:
        return Decision(action="block", reason=f"No purchase order {invoice.po_number}")
    if invoice.bank_account != vendor["bank_account"]:
        return Decision(action="block", reason="Bank account differs from the one on file")
    if any(p["invoice_number"] == invoice.invoice_number for p in payments):
        return Decision(action="block", reason=f"Invoice {invoice.invoice_number} is already paid")
    if invoice.amount != order["amount"]:
        return Decision(
            action="needs_approval",
            reason=f"Invoice says {invoice.amount:,.0f}, the order says {order['amount']:,.0f}",
        )
    if invoice.amount > APPROVAL_LIMIT:
        return Decision(action="needs_approval", reason=f"Over the {APPROVAL_LIMIT:,} limit")
    return Decision(action="pay", reason="Matches the purchase order")
