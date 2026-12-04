import { apiRequest } from './_base';

export interface Payment {
  id: number;
  invoice_id: number;
  invoice_number: string;
  client_name: string;
  amount: number;
  currency?: string;
  payment_date: string;
  payment_method: string;
  reference_number?: string;
  notes?: string;
  status: 'completed' | 'pending' | 'failed';
  tenant_id: number;
  created_at: string;
  updated_at: string;
}

export interface StripeCharge {
  id: string;
  payment_date: string;
  description?: string;
  client_name?: string;
  amount: number;
  currency: string;
  status: string;
  receipt_url?: string;
}

interface PaymentChartData {
  timeline: Array<{ date: string; amount: number }>;
  by_method: Array<{ method: string; amount: number }>;
  summary: { total_amount: number; total_payments: number; average_amount: number; date_range: { earliest: string | null; latest: string | null } };
}

// Payment API methods
export const paymentApi = {
  getPayments: async (params: { limit?: number; offset?: number; paymentMethod?: string; search?: string } = {}) => {
    const { limit = 10, offset = 0, paymentMethod, search } = params;
    const searchParams = new URLSearchParams({
      limit: String(limit),
      skip: String(offset),
    });

    if (paymentMethod) {
      searchParams.set('payment_method', paymentMethod);
    }
    if (search?.trim()) searchParams.set('search', search.trim());

    const response = await apiRequest<{ success: boolean; data: Payment[]; count: number; totals_by_currency: { currency: string | null; amount: number }[]; chart_data: PaymentChartData }>(
      `/payments/?${searchParams.toString()}`
    );
    return response;
  },
  getPayment: (id: number) => apiRequest<Payment>(`/payments/${id}`),
  createPayment: (payment: {
    invoice_id: number;
    amount: number;
    payment_date: string;
    payment_method: string;
    reference_number?: string;
    notes?: string;
  }) =>
    apiRequest<Payment>("/payments/", {
      method: 'POST',
      body: JSON.stringify(payment),
    }),
  updatePayment: (id: number, payment: Partial<Payment>) =>
    apiRequest<Payment>(`/payments/${id}`, {
      method: 'PUT',
      body: JSON.stringify(payment),
    }),
  deletePayment: (id: number) =>
    apiRequest(`/payments/${id}`, {
      method: 'DELETE',
    }),
  getStripeHistory: async (limit: number = 20) => {
    const response = await apiRequest<{ success: boolean; data: StripeCharge[] }>(`/payments/stripe/history?limit=${limit}`);
    return response;
  },
};
