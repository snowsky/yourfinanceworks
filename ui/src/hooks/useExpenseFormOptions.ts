import { useEffect, useState } from 'react';
import { approvalApi, clientApi, linkApi } from '@/lib/api';

export interface ExpenseFormOptions {
  clients: Array<{ id: number; name: string }>;
  invoices: Array<{ id: number; number: string; client_id: number; client_name: string }>;
  approvers: Array<{ id: number; name: string; email: string }>;
  approvalsNotLicensed: boolean;
}

/** The choices offered by the expense forms. Each list loads on its own, so one failing leaves the rest usable. */
export function useExpenseFormOptions(): ExpenseFormOptions {
  const [options, setOptions] = useState<ExpenseFormOptions>({
    clients: [], invoices: [], approvers: [], approvalsNotLicensed: false,
  });

  useEffect(() => {
    let active = true;
    const add = (part: Partial<ExpenseFormOptions>) => {
      if (active) setOptions(current => ({ ...current, ...part }));
    };
    const load = async () => {
      await Promise.all([
        linkApi.getInvoicesBasic().then(invoices => add({ invoices })).catch(console.error),
        clientApi.getClients(0, 500)
          .then(res => add({ clients: res.items.map(c => ({ id: c.id, name: c.name })) }))
          .catch(console.error),
        approvalApi.getApprovers().then(approvers => add({ approvers })).catch(error => {
          const message = error instanceof Error ? error.message : String(error);
          if (message.includes('not included in your current license') || message.includes('requires a valid license')) {
            add({ approvalsNotLicensed: true });
          } else {
            console.error('Failed to fetch approvers:', error);
          }
        }),
      ]);
    };
    load();
    return () => { active = false; };
  }, []);

  return options;
}
