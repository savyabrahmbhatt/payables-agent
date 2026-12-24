import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { Ledger, LedgerError } from "./ledger.js";

const data = join(import.meta.dirname, "../../data");
const freshFile = () => join(mkdtempSync(join(tmpdir(), "ledger-")), "payments.jsonl");
const payment = {
  vendor_id: "V1",
  invoice_number: "TEST-1",
  amount: 100,
  idempotency_key: "key-0001",
};

test("the same key pays once", () => {
  const ledger = new Ledger(data, freshFile());
  const first = ledger.createPayment(payment);
  const second = ledger.createPayment(payment);
  assert.equal(first.created, true);
  assert.equal(second.created, false);
  assert.equal(second.payment.id, first.payment.id);
});

test("the same key with a different amount is refused", () => {
  const ledger = new Ledger(data, freshFile());
  ledger.createPayment(payment);
  assert.throws(() => ledger.createPayment({ ...payment, amount: 999 }), LedgerError);
});

test("payments survive a restart", () => {
  const file = freshFile();
  new Ledger(data, file).createPayment(payment);
  const restarted = new Ledger(data, file);
  assert.equal(restarted.createPayment(payment).created, false);
});

test("an unknown order is an error", () => {
  assert.throws(() => new Ledger(data, freshFile()).findOrder("PO-0"), LedgerError);
});
