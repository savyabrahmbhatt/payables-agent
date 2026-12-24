"""These run the real MCP server. Claude is replaced, so they are free."""

import asyncio
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from payables.cli import main
from payables.evaluate import AnswerKey, evaluate_decisions, load_cases
from payables.extract import ClaudeExtractor, Invoice, NoUsableOutput, RegexExtractor, Usage
from payables.graph import build_graph, cost_usd, outcome
from payables.ledger import ToolUnavailable, open_ledger

CASES = {c["id"]: c for c in load_cases()}
CONFIG = {"configurable": {"thread_id": "test"}}


def test_every_case_is_right_when_the_fields_are_right():
    rows = asyncio.run(evaluate_decisions(AnswerKey(list(CASES.values()))))
    assert [r for r in rows if r["got"] != r["expected"]] == []


@pytest.mark.parametrize(("answer", "expected"), [(True, "paid"), (False, "rejected")])
def test_a_person_decides(tmp_path, answer, expected):
    async def run():
        async with open_ledger(tmp_path / "p.jsonl") as ledger:
            graph = build_graph(AnswerKey(list(CASES.values())), ledger, InMemorySaver())
            stopped = await graph.ainvoke({"text": CASES["inv-05"]["text"]}, CONFIG)
            assert outcome(stopped) == "needs_approval"
            assert not (tmp_path / "p.jsonl").exists()  # nothing is paid while waiting
            return await graph.ainvoke(Command(resume=answer), CONFIG)

    assert outcome(asyncio.run(run())) == expected


class LosesFirstReply:
    """The first payment reaches the server, but its reply never comes back."""

    def __init__(self, ledger):
        self.ledger, self.lost = ledger, False

    async def call(self, tool, arguments):
        result = await self.ledger.call(tool, arguments)
        if tool == "create_payment" and not self.lost:
            self.lost = True
            raise ToolUnavailable("reply lost")
        return result


def test_a_lost_reply_does_not_pay_twice(tmp_path):
    async def run():
        async with open_ledger(tmp_path / "p.jsonl") as ledger:
            graph = build_graph(
                AnswerKey(list(CASES.values())),
                LosesFirstReply(ledger),
                InMemorySaver(),
                retry_wait=0,
            )
            return await graph.ainvoke({"text": CASES["inv-01"]["text"]}, CONFIG)

    assert outcome(asyncio.run(run())) == "paid"
    assert len((tmp_path / "p.jsonl").read_text().splitlines()) == 1


def test_approval_works_across_separate_commands(tmp_path, capsys):
    file = tmp_path / "big.txt"
    file.write_text(CASES["inv-05"]["text"], encoding="utf-8")
    options = ["--reader", "regex", "--state", str(tmp_path / "state")]
    main(["run", str(file), *options])
    assert "needs_approval" in capsys.readouterr().out
    main(["approve", "big", *options])
    assert "paid" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="not waiting"):
        main(["approve", "big", *options])


def fake_client(stop_reason="end_turn"):
    async def parse(**request):
        return SimpleNamespace(
            stop_reason=stop_reason,
            model=request["model"],
            parsed_output=Invoice(**CASES["inv-01"]["fields"]),
            usage=SimpleNamespace(input_tokens=1000, output_tokens=100),
        )

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def test_claude_usage_is_kept_and_priced():
    _, usage = asyncio.run(ClaudeExtractor(fake_client()).extract("text"))
    assert cost_usd(usage) == pytest.approx(0.006)
    assert cost_usd(Usage("unknown-model", 1, 1)) is None


def test_cut_off_reply_is_an_error():
    with pytest.raises(NoUsableOutput):
        asyncio.run(ClaudeExtractor(fake_client("max_tokens")).extract("text"))


def test_regex_reads_the_standard_layout():
    invoice, _ = asyncio.run(RegexExtractor().extract(CASES["inv-01"]["text"]))
    assert invoice == Invoice(**CASES["inv-01"]["fields"])
