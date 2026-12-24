"""Command line: payables run | approve | reject | eval-decisions | eval-failures"""

import argparse
import asyncio
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from .evaluate import decisions_report, evaluate_decisions, evaluate_failures, failures_report
from .extract import DEFAULT_MODEL, ClaudeExtractor, Extractor, RegexExtractor
from .graph import build_graph, outcome
from .ledger import ROOT, open_ledger
from .tracing import trace_to_file


def make_extractor(args) -> Extractor:
    if args.reader == "regex":
        return RegexExtractor()
    import anthropic

    return ClaudeExtractor(anthropic.AsyncAnthropic(), args.model)


async def step(args, graph_input) -> None:
    """Start or resume a run. Its state lives in SQLite, so each command is a new process."""
    folder = Path(args.state)
    folder.mkdir(parents=True, exist_ok=True)
    trace_to_file(folder / "traces.jsonl")
    async with (
        AsyncSqliteSaver.from_conn_string(str(folder / "runs.db")) as saver,
        open_ledger(folder / "payments.jsonl") as ledger,
    ):
        graph = build_graph(make_extractor(args), ledger, saver)
        config = {"configurable": {"thread_id": args.run_id}}
        waiting = (await graph.aget_state(config)).next == ("ask_human",)
        ready = isinstance(graph_input, Command) == waiting
        state = await graph.ainvoke(graph_input, config) if ready else None
    if state is None:
        needs = "is waiting for approve or reject" if waiting else "is not waiting for an answer"
        raise SystemExit(f"{args.run_id} {needs}")
    print(f"{args.run_id}: {outcome(state)}. {state['decision']['reason']}")
    if "payment_id" in state:
        print(f"Payment {state['payment_id']}")
    elif outcome(state) == "needs_approval":
        print(f"Next: payables approve {args.run_id}   or   payables reject {args.run_id}")


def write(name: str, text: str) -> None:
    print(text)
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / name).write_text(text, encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="payables", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="process one invoice file")
    run.add_argument("invoice", type=Path)
    run.add_argument("--run-id", help="defaults to the file name")
    answers = [
        commands.add_parser(name, help=f"{name} a waiting payment")
        for name in ("approve", "reject")
    ]
    for command in answers:
        command.add_argument("run_id")
    decisions = commands.add_parser("eval-decisions", help="score the 20 test invoices")
    failures = commands.add_parser("eval-failures", help="measure recovery (free, no API key)")
    failures.add_argument("--rate", type=float, default=0.2)
    failures.add_argument("--seeds", type=int, default=25)
    for command in (run, *answers, decisions):
        command.add_argument("--reader", choices=["claude", "regex"], default="claude")
        command.add_argument("--model", default=DEFAULT_MODEL)
    for command in (run, *answers):
        command.add_argument("--state", default=".payables", help="folder for saved runs")
    args = parser.parse_args(argv)

    match args.command:
        case "run":
            args.run_id = args.run_id or args.invoice.stem
            asyncio.run(step(args, {"text": args.invoice.read_text(encoding="utf-8")}))
        case "approve" | "reject":
            asyncio.run(step(args, Command(resume=args.command == "approve")))
        case "eval-decisions":
            rows = asyncio.run(evaluate_decisions(make_extractor(args)))
            write(f"decisions-{args.reader}.md", decisions_report(rows))
        case "eval-failures":
            rows = asyncio.run(evaluate_failures(args.rate, args.seeds))
            write("failures.md", failures_report(rows, args.rate))
