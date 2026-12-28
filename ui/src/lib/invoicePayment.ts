/**
 * How an invoice's status and paid amount move together in the edit form.
 * Follows the server's rules (api/core/utils/payment_status.py).
 */
const PAYMENT_DRIVEN = ["paid", "partially_paid"];

/** The server refuses payments on these. */
export const PAYMENT_LOCKED = ["cancelled", "rejected", "pending_approval"];

export interface PaymentState {
  status: string;
  paid: number;
}

/** The paid amount after the user picks a status. It never drops recorded payments the user hasn't cleared. */
export function paidAfterStatus(status: string, current: number, saved: PaymentState, total: number): number {
  if (status === "paid") return Math.max(total, saved.paid);
  if (status === "partially_paid") return current > 0 && current < total ? current : saved.paid;
  return Math.min(current, saved.paid);
}

/** The status after the user types a paid amount. */
export function statusAfterPaid(paid: number, current: string, saved: PaymentState, total: number): string {
  if (paid === saved.paid) return saved.status;
  if (paid > 0) return paid >= total ? "paid" : "partially_paid";
  return PAYMENT_DRIVEN.includes(current) ? saved.status : current;
}

/**
 * All payments cleared and no other status picked: the server puts back the
 * status from before the payment, which this page doesn't know.
 */
export function restoresStatus(next: PaymentState, saved: PaymentState): boolean {
  return next.paid === 0 && saved.paid > 0 && next.status === saved.status && PAYMENT_DRIVEN.includes(saved.status);
}

/** Statuses that would contradict the payments left on the invoice. */
export function contradictsPayments(status: string, paid: number, total: number): boolean {
  if (paid <= 0) return false;
  return status === "draft" || status === "pending" || (status === "overdue" && paid >= total);
}

/** Translation key for why the payment can't be saved, or null. An invoice that already was this way still saves. */
export function paymentProblem(next: PaymentState, saved: PaymentState, total: number): string | null {
  if (next.paid > total && next.paid > saved.paid) return "invoices.validation.overpaid";
  const unchanged = next.status === saved.status && next.paid === saved.paid;
  if (next.status === "partially_paid" && !unchanged && !restoresStatus(next, saved) && !(next.paid > 0 && next.paid < total)) {
    return "invoices.validation.partial_payment";
  }
  return null;
}

/**
 * The status to send. For a payment, send the stored one: the server then works
 * out (partially) paid itself, and remembers what to go back to if the payment is removed.
 */
export function statusToSend(next: PaymentState, saved: PaymentState): string {
  const derived = PAYMENT_DRIVEN.includes(next.status) && next.paid > 0 && !PAYMENT_LOCKED.includes(saved.status);
  return derived ? saved.status : next.status;
}
