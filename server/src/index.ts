import { McpServer } from "@modelcontextprotocol/server";
import { serveStdio } from "@modelcontextprotocol/server/stdio";
import { z } from "zod";
import { Ledger, LedgerError } from "./ledger.js";

const { LEDGER_DATA, LEDGER_PAYMENTS } = process.env;
if (!LEDGER_DATA || !LEDGER_PAYMENTS) {
  console.error("Set LEDGER_DATA (data folder) and LEDGER_PAYMENTS (file for new payments)");
  process.exit(1);
}
const ledger = new Ledger(LEDGER_DATA, LEDGER_PAYMENTS);

/** Runs a ledger call. Expected problems go back as readable tool errors. */
function reply(run: () => Record<string, unknown>) {
  try {
    const result = run();
    return {
      content: [{ type: "text" as const, text: JSON.stringify(result) }],
      structuredContent: result,
    };
  } catch (error) {
    if (!(error instanceof LedgerError)) throw error;
    return { content: [{ type: "text" as const, text: error.message }], isError: true };
  }
}

serveStdio(() => {
  const server = new McpServer({ name: "ledger", version: "0.1.0" });

  server.registerTool(
    "find_purchase_order",
    {
      description: "Get a purchase order and its vendor, including the bank account on file.",
      inputSchema: z.object({ number: z.string().min(1) }),
      annotations: { readOnlyHint: true },
    },
    async ({ number }) => reply(() => ledger.findOrder(number)),
  );

  server.registerTool(
    "list_payments",
    {
      description: "List payments already made to a vendor. Use it to spot duplicate invoices.",
      inputSchema: z.object({ vendor_id: z.string().min(1) }),
      annotations: { readOnlyHint: true },
    },
    async ({ vendor_id }) => reply(() => ({ payments: ledger.listPayments(vendor_id) })),
  );

  server.registerTool(
    "create_payment",
    {
      description:
        "Pay a vendor. Retry with the same idempotency_key if the reply is lost: it pays only once.",
      inputSchema: z.object({
        vendor_id: z.string().min(1),
        invoice_number: z.string().min(1),
        amount: z.number().positive(),
        idempotency_key: z.string().min(8),
      }),
      annotations: { destructiveHint: true, idempotentHint: true },
    },
    async (request) => reply(() => ledger.createPayment(request)),
  );

  return server;
});

// The client closes stdin when it is finished. Exit then, so no server is left behind.
process.stdin.on("end", () => process.exit(0));
