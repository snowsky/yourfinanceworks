import type React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { cn, formatCalendarDate } from "@/lib/utils";
import { Invoice } from "@/lib/api";
import { MoreVertical, Pencil, Copy, Trash2, Eye, Share2 } from "lucide-react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";

interface InvoiceCardProps {
  invoice: Invoice;
  onClone?: (id: number) => void;
  onDelete?: (id: number) => void;
  onShare?: (id: number) => void;
  /** Company time zone, used only for invoices saved with a real timestamp. */
  timezone?: string;
  /** Review state and its actions. */
  review?: React.ReactNode;
  canPerformActions?: boolean;
  selected?: boolean;
  onSelectionChange?: (selected: boolean) => void;
  key?: React.Key;
}

export const getStatusConfig = (status: string) => {
  switch (status) {
    case 'paid':
      return {
        variant: 'default' as const,
        className: 'status-paid',
        icon: '✓'
      };
    case 'pending':
      return {
        variant: 'secondary' as const,
        className: 'status-pending',
        icon: '⏳'
      };
    case 'overdue':
      return {
        variant: 'destructive' as const,
        className: 'status-overdue',
        icon: '⚠️'
      };
    case 'partially_paid':
      return {
        variant: 'outline' as const,
        className: 'status-partially-paid',
        icon: '◐'
      };
    case 'pending_approval':
      return {
        variant: 'secondary' as const,
        className: 'status-pending-approval',
        icon: '🕓'
      };
    case 'approved':
      return {
        variant: 'default' as const,
        className: 'status-approved',
        icon: '☑'
      };
    case 'rejected':
      return {
        variant: 'destructive' as const,
        className: 'status-rejected',
        icon: '✕'
      };
    case 'sent':
      return {
        variant: 'secondary' as const,
        className: 'status-sent',
        icon: '✉'
      };
    default:
      return {
        variant: 'outline' as const,
        className: 'bg-muted/50 text-muted-foreground',
        icon: '📄'
      };
  }
};

export function InvoiceCard({ invoice, onClone, onDelete, onShare, timezone, review, canPerformActions = true, selected = false, onSelectionChange }: InvoiceCardProps) {
  const { t, i18n } = useTranslation();
  const locale = i18n?.resolvedLanguage;
  const statusConfig = getStatusConfig(invoice.status);
  const isCancelled = invoice.status === 'cancelled';
  const outstandingBalance = invoice.amount - (invoice.paid_amount || 0);
  const isOverdue = invoice.status === 'overdue';

  return (
    <Card className={cn("min-w-0 transition-colors", selected && "border-primary bg-primary/5")}>
      <CardContent className="flex h-full flex-col gap-4 p-4 sm:p-5">
        <div className="flex items-start gap-3">
          {canPerformActions && (
            <Checkbox
              checked={selected}
              onCheckedChange={(value) => onSelectionChange?.(value === true)}
              aria-label={t('invoices.select_named', { number: invoice.number })}
              className="mt-1"
            />
          )}
          <div className="min-w-0 flex-1">
            <h3 className="text-base font-semibold leading-snug">
              <Link
                to={`/invoices/view/${invoice.id}`}
                className="break-words rounded-sm underline-offset-4 hover:text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {invoice.number}
              </Link>
            </h3>
            <p className="break-words text-sm text-muted-foreground">{invoice.client_name}</p>
          </div>
          {canPerformActions && (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="-mr-2 -mt-2 h-11 w-11 shrink-0" aria-label={t("invoices.actions_for", { number: invoice.number })}>
                  <MoreVertical className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem asChild>
                  <Link to={`/invoices/view/${invoice.id}`} className="flex items-center w-full">
                    <Eye className="mr-2 h-4 w-4" />
                    {t('invoices.view_invoice')}
                  </Link>
                </DropdownMenuItem>
                <DropdownMenuItem asChild>
                  <Link to={`/invoices/edit/${invoice.id}`} className="flex items-center w-full">
                    <Pencil className="mr-2 h-4 w-4" />
                    {t('invoices.edit_invoice')}
                  </Link>
                </DropdownMenuItem>
                <DropdownMenuItem onClick={() => onClone?.(invoice.id)}>
                  <Copy className="mr-2 h-4 w-4" />
                  {t('invoices.clone_invoice')}
                </DropdownMenuItem>
                {onShare && (
                  <DropdownMenuItem onClick={() => onShare(invoice.id)}>
                    <Share2 className="mr-2 h-4 w-4" />
                    {t('invoices.share')}
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem
                  onClick={() => onDelete?.(invoice.id)}
                  className="text-destructive focus:text-destructive"
                >
                  <Trash2 className="mr-2 h-4 w-4" />
                  {t('invoices.delete_invoice')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <span className="text-xl font-semibold tabular-nums">
            <CurrencyDisplay amount={invoice.amount} currency={invoice.currency} />
          </span>
          <Badge variant="outline" className={cn(statusConfig.className, "font-medium")}>
            {t(`invoices.status.${invoice.status}`)}
          </Badge>
        </div>

        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm [&>dd]:text-right [&>dt]:text-muted-foreground">
          <dt>{t('invoices.due_label')}</dt>
          <dd className={cn("font-medium", isOverdue && "text-destructive")}>
            {formatCalendarDate(invoice.due_date, locale, timezone)}
          </dd>
          <dt>{t('invoices.table.invoice_date')}</dt>
          <dd>{formatCalendarDate(invoice.created_at, locale, timezone)}</dd>
          <dt>{t('invoices.paid_label')}</dt>
          <dd className="tabular-nums">
            <CurrencyDisplay amount={invoice.paid_amount || 0} currency={invoice.currency} />
          </dd>
          <dt>{t('invoices.outstanding_label')}</dt>
          <dd className={cn("font-medium tabular-nums", !isCancelled && outstandingBalance > 0 && "text-warning")}>
            {isCancelled ? '—' : <CurrencyDisplay amount={outstandingBalance} currency={invoice.currency} />}
          </dd>
        </dl>

        {(review || (invoice.labels?.length ?? 0) > 0) && (
          <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-border/60 pt-3">
            {review}
            {invoice.labels?.map((label) => (
              <Badge key={label} variant="outline" className="border-primary/20 bg-primary/10 font-medium text-primary">
                {label}
              </Badge>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
