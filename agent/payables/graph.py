"""The agent as a LangGraph graph.

read -> look_up -> check -> pay                    (matches the order)
                         -> ask_human -> pay       (a person said yes)
                         -> END                    (blocked, or a person said no)

LangGraph saves the state after every step, so a run can stop for a person, or crash, and
continue later from the last finished step.
"""

from typing import Literal, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, interrupt

from .extract import Extractor, Invoice, Usage
from .ledger import Ledger, ToolRefused, ToolUnavailable
from .policy import Decision, decide
from .tracing import tracer


class State(TypedDict, total=False):
    text: str
    invoice: dict
    usage: dict | None
    order: dict | None
    vendor: dict | None
    payments: list[dict]
    decision: dict
    approved: bool
    payment_id: str


def build_graph(
    extractor: Extractor,
    ledger: Ledger,
    checkpointer,
    *,
    max_attempts: int = 5,
    stable_key: bool = True,
    retry_wait: float = 0.5,
):
    """stable_key=False makes a new key for every attempt. It exists to show what goes wrong."""

    async def read(state: State) -> State:
        with tracer.start_as_current_span("read") as span:
            invoice, usage = await extractor.extract(state["text"])
            if usage:
                span.set_attribute("gen_ai.usage.input_tokens", usage.input_tokens)
                span.set_attribute("gen_ai.usage.output_tokens", usage.output_tokens)
            return {"invoice": invoice.model_dump(), "usage": vars(usage) if usage else None}

    async def look_up(state: State) -> State:
        number = state["invoice"]["po_number"]
        if number is None:
            return {"order": None, "vendor": None, "payments": []}
        try:
            found = await ledger.call("find_purchase_order", {"number": number})
        except ToolRefused:
            return {"order": None, "vendor": None, "payments": []}
        paid = await ledger.call("list_payments", {"vendor_id": found["vendor"]["id"]})
        return {"order": found["order"], "vendor": found["vendor"], "payments": paid["payments"]}

    def check(state: State) -> State:
        invoice = Invoice(**state["invoice"])
        decision = decide(invoice, state["order"], state["vendor"], state["payments"])
        return {"decision": decision.model_dump()}

    def after_check(state: State) -> Literal["pay", "ask_human", "__end__"]:
        action = Decision(**state["decision"]).action
        return {"pay": "pay", "needs_approval": "ask_human", "block": END}[action]

    def ask_human(state: State) -> State:
        # interrupt() saves the run and stops. It returns once someone resumes with an answer.
        answer = interrupt({"invoice": state["invoice"], "reason": state["decision"]["reason"]})
        return {"approved": answer is True}

    def after_human(state: State) -> Literal["pay", "__end__"]:
        return "pay" if state["approved"] else END

    async def pay(state: State) -> State:
        invoice, vendor = state["invoice"], state["vendor"]
        # Built from the invoice itself, so every retry sends the same key.
        key = f"{vendor['id']}:{invoice['invoice_number']}" if stable_key else str(uuid4())
        result = await ledger.call(
            "create_payment",
            {
                "vendor_id": vendor["id"],
                "invoice_number": invoice["invoice_number"],
                "amount": invoice["amount"],
                "idempotency_key": key,
            },
        )
        return {"payment_id": result["payment"]["id"]}

    retry = RetryPolicy(
        max_attempts=max_attempts,
        initial_interval=retry_wait,
        jitter=retry_wait > 0,  # a random extra delay, so clients do not retry in step
        retry_on=(ToolUnavailable, TimeoutError),
    )
    graph = StateGraph(State)
    graph.add_node("read", read)
    graph.add_node("look_up", look_up, retry_policy=retry)
    graph.add_node("check", check)
    graph.add_node("ask_human", ask_human)
    graph.add_node("pay", pay, retry_policy=retry)
    graph.add_edge(START, "read")
    graph.add_edge("read", "look_up")
    graph.add_edge("look_up", "check")
    graph.add_conditional_edges("check", after_check)
    graph.add_conditional_edges("ask_human", after_human)
    graph.add_edge("pay", END)
    return graph.compile(checkpointer=checkpointer)


def outcome(state: dict) -> str:
    """paid, needs_approval, blocked or rejected, from the state a run returned."""
    if state.get("payment_id"):
        return "paid"
    if "__interrupt__" in state:
        return "needs_approval"
    return "rejected" if state.get("approved") is False else "blocked"


def cost_usd(usage: Usage) -> float | None:
    """List price of one call, or None for a model that is not in the table."""
    prices = {  # US dollars per million tokens (input, output), checked December 2026
        "claude-opus-5-6": (4.00, 20.00),
        "claude-sonnet-5-6": (2.00, 10.00),
        "claude-haiku-5-5": (0.10, 0.50),
    }
    if usage.model not in prices:
        return None
    per_input, per_output = prices[usage.model]
    return (usage.input_tokens * per_input + usage.output_tokens * per_output) / 1_000_000
