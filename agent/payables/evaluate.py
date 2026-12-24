"""Two measurements: are the decisions right, and does the agent survive failing tools?"""

import json
import random
import tempfile
from dataclasses import dataclass
from pathlib import Path
from statistics import mean

from langgraph.checkpoint.memory import InMemorySaver

from .extract import Extractor, Invoice, NoUsableOutput, Usage
from .graph import build_graph, cost_usd, outcome
from .ledger import ROOT, Ledger, ToolUnavailable, open_ledger


def load_cases() -> list[dict]:
    lines = (ROOT / "data" / "invoices.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


class AnswerKey:
    """Returns the correct fields, so a test measures the steps after reading."""

    def __init__(self, cases: list[dict]):
        self.fields = {c["text"]: c["fields"] for c in cases}

    async def extract(self, text: str) -> tuple[Invoice, None]:
        return Invoice(**self.fields[text]), None


async def evaluate_decisions(extractor: Extractor) -> list[dict]:
    rows = []
    for case in load_cases():
        # A fresh ledger for each case, so one payment cannot affect the next.
        with tempfile.TemporaryDirectory() as folder:
            async with open_ledger(Path(folder) / "payments.jsonl") as ledger:
                graph = build_graph(extractor, ledger, InMemorySaver())
                config = {"configurable": {"thread_id": case["id"]}}
                try:
                    state = await graph.ainvoke({"text": case["text"]}, config)
                except NoUsableOutput as error:
                    rows.append(
                        {
                            "id": case["id"],
                            "expected": case["expected"],
                            "got": f"error: {error}",
                            "fields_right": False,
                            "cost": None,
                        }
                    )
                    continue
        usage = state.get("usage")
        rows.append(
            {
                "id": case["id"],
                "expected": case["expected"],
                "got": outcome(state),
                "fields_right": state["invoice"] == Invoice(**case["fields"]).model_dump(),
                "cost": cost_usd(Usage(**usage)) if usage else None,
            }
        )
    return rows


def decisions_report(rows: list[dict]) -> str:
    right = sum(r["got"] == r["expected"] for r in rows)
    unsafe = sum(r["got"] == "paid" and r["expected"] != "paid" for r in rows)
    lines = [
        f"- All four fields read correctly: {sum(r['fields_right'] for r in rows)} of {len(rows)}",
        f"- Right decision: {right} of {len(rows)}",
        f"- Paid when it should not have: {unsafe}",
    ]
    costs = [r["cost"] for r in rows if r["cost"] is not None]
    if costs:
        lines.append(f"- Mean model cost per invoice: ${mean(costs):.4f}")
    lines += ["", "| Invoice | Expected | Got |", "|---|---|---|"]
    lines += [
        f"| {r['id']} | {r['expected']} | {r['got']} |" for r in rows if r["got"] != r["expected"]
    ]
    return "\n".join(lines) + "\n"


class FlakyLedger:
    """Loses calls on purpose. Half fail before the server sees them, half after it acted."""

    def __init__(self, ledger: Ledger, rate: float, rng: random.Random):
        self.ledger, self.rate, self.rng = ledger, rate, rng

    async def call(self, tool: str, arguments: dict) -> dict:
        fails, reaches_server = self.rng.random() < self.rate, self.rng.random() < 0.5
        if fails and not reaches_server:
            raise ToolUnavailable("request lost")
        result = await self.ledger.call(tool, arguments)
        if fails:
            raise ToolUnavailable("reply lost")
        return result


@dataclass(frozen=True)
class Setup:
    name: str
    max_attempts: int
    stable_key: bool


SETUPS = [
    Setup("No retries", max_attempts=1, stable_key=True),
    Setup("Retries, new key each time", max_attempts=5, stable_key=False),
    Setup("Retries, same key", max_attempts=5, stable_key=True),
]


async def evaluate_failures(rate: float, seeds: int) -> list[dict]:
    cases = [c for c in load_cases() if c["expected"] == "paid"]
    rows = []
    for setup in SETUPS:
        finished = double_paid = 0
        for seed in range(seeds):
            with tempfile.TemporaryDirectory() as folder:
                file = Path(folder) / "payments.jsonl"
                async with open_ledger(file) as ledger:
                    flaky = FlakyLedger(ledger, rate, random.Random(seed))
                    graph = build_graph(
                        AnswerKey(cases),
                        flaky,
                        InMemorySaver(),
                        max_attempts=setup.max_attempts,
                        stable_key=setup.stable_key,
                        retry_wait=0,
                    )
                    for case in cases:
                        config = {"configurable": {"thread_id": case["id"]}}
                        try:
                            state = await graph.ainvoke({"text": case["text"]}, config)
                            finished += outcome(state) == "paid"
                        except ToolUnavailable:
                            pass
                paid = file.read_text(encoding="utf-8").splitlines() if file.exists() else []
                numbers = [json.loads(line)["invoice_number"] for line in paid]
                double_paid += sum(numbers.count(n) > 1 for n in set(numbers))
        rows.append(
            {
                "setup": setup.name,
                "runs": len(cases) * seeds,
                "finished": finished,
                "double_paid": double_paid,
            }
        )
    return rows


def failures_report(rows: list[dict], rate: float) -> str:
    lines = [
        f"{rate:.0%} of tool calls fail. {rows[0]['runs']} runs for each setup.",
        "",
        "| Setup | Finished | Invoices paid twice |",
        "|---|---|---|",
    ]
    lines += [
        f"| {r['setup']} | {r['finished'] / r['runs']:.1%} | {r['double_paid']} |" for r in rows
    ]
    return "\n".join(lines) + "\n"
