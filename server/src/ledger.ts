import { appendFileSync, existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

export interface Vendor {
  id: string;
  name: string;
  bank_account: string;
}

export interface PurchaseOrder {
  number: string;
  vendor_id: string;
  amount: number;
}

export interface Payment {
  id: string;
  vendor_id: string;
  invoice_number: string;
  amount: number;
  idempotency_key: string;
}

export type NewPayment = Omit<Payment, "id">;

/** Thrown for requests that will fail every time, so the caller should not retry them. */
export class LedgerError extends Error {}

function readJson<T>(folder: string, name: string): T {
  return JSON.parse(readFileSync(join(folder, name), "utf8")) as T;
}

/** Vendors and orders are read-only. Payments are appended to a file, one per line. */
export class Ledger {
  private readonly vendors: Vendor[];
  private readonly orders: PurchaseOrder[];
  private readonly payments: Payment[];

  constructor(
    dataFolder: string,
    private readonly paymentsFile: string,
  ) {
    this.vendors = readJson(dataFolder, "vendors.json");
    this.orders = readJson(dataFolder, "purchase_orders.json");
    this.payments = readJson(dataFolder, "past_payments.json");
    if (existsSync(paymentsFile)) {
      for (const line of readFileSync(paymentsFile, "utf8").split("\n")) {
        if (line) this.payments.push(JSON.parse(line) as Payment);
      }
    }
  }

  findOrder(number: string): { order: PurchaseOrder; vendor: Vendor } {
    const order = this.orders.find((o) => o.number === number);
    const vendor = this.vendors.find((v) => v.id === order?.vendor_id);
    if (!order || !vendor) throw new LedgerError(`No purchase order ${number}`);
    return { order, vendor };
  }

  listPayments(vendorId: string): Payment[] {
    return this.payments.filter((p) => p.vendor_id === vendorId);
  }

  /** Repeating a request with the same key returns the first payment and pays nothing more. */
  createPayment(request: NewPayment): { payment: Payment; created: boolean } {
    const earlier = this.payments.find((p) => p.idempotency_key === request.idempotency_key);
    if (earlier) {
      const same =
        earlier.vendor_id === request.vendor_id &&
        earlier.invoice_number === request.invoice_number &&
        earlier.amount === request.amount;
      if (!same) throw new LedgerError("This idempotency key was used for a different payment");
      return { payment: earlier, created: false };
    }
    if (!this.vendors.some((v) => v.id === request.vendor_id)) {
      throw new LedgerError(`No vendor ${request.vendor_id}`);
    }
    const payment = { id: `PAY-${this.payments.length + 1}`, ...request };
    // Written to disk first, so a crash cannot forget a payment that was reported as made.
    appendFileSync(this.paymentsFile, JSON.stringify(payment) + "\n", { flush: true });
    this.payments.push(payment);
    return { payment, created: true };
  }
}
