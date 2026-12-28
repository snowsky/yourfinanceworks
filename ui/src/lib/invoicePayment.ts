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

/** The paid amount after the user picks a status. Only "Paid" may change what is already recorded. */
export function paidAfterStatus(status: string, current: number, saved: PaymentState, total: number): number {
  if (status === "paid") return Math.max(total, saved.paid);
  if (status === "partially_paid" && current > 0 && current < total) return current;
  return saved.paid;
}

/** The status after the user types a paid amount. */
export function statusAfterPaid(paid: number, current: string, saved: PaymentState, total: number): string {
  if (paid === saved.paid) return saved.status;
  if (paid > 0) return paid >= total ? "paid" : "partially_paid";
  if (!PAYMENT_DRIVEN.includes(current)) return current;
  return PAYMENT_DRIVEN.includes(saved.status) ? "pending" : saved.status;
}

/** Statuses that would contradict the payments already recorded. */
export function contradictsPayments(status: string, savedPaid: number, total: number): boolean {
  if (savedPaid <= 0) return false;
  return status === "draft" || status === "pending" || (status === "overdue" && savedPaid >= total);
}

/** Translation key for why the payment can't be saved, or null. An invoice that already was this way still saves. */
export function paymentProblem(next: PaymentState, saved: PaymentState, total: number): string | null {
  if (next.paid > total && next.paid > saved.paid) return "invoices.validation.overpaid";
  const unchanged = next.status === saved.status && next.paid === saved.paid;
  if (next.status === "partially_paid" && !unchanged && !(next.paid > 0 && next.paid < total)) {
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
