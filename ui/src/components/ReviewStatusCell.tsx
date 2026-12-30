import {
  AlertCircle,
  CheckCircle2,
  Clock3,
  Eye,
  FileSearch,
  Loader2,
  RefreshCcw,
  RotateCcw,
  ShieldCheck,
  X,
  XCircle,
} from 'lucide-react';
import type React from 'react';
import { useTranslation } from 'react-i18next';

import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import { cn, formatDate } from '@/lib/utils';

export type ReviewStatus =
  | 'not_started'
  | 'pending'
  | 'diff_found'
  | 'no_diff'
  | 'reviewed'
  | 'failed'
  | 'rejected';

interface ReviewStatusCellProps {
  status?: ReviewStatus | null;
  reviewedAt?: string | null;
  hasReport?: boolean;
  onView?: () => void;
  onRun?: () => void;
  onCancel?: () => void;
  labels?: Partial<Record<'view' | 'run' | 'cancel' | 'clear', string>>;
  className?: string;
  /** Drop the explanatory second line; it stays available as a tooltip. */
  compact?: boolean;
}

const statusConfig: Record<ReviewStatus, {
  icon: typeof ShieldCheck;
  badgeClass: string;
}> = {
  diff_found: {
    icon: AlertCircle,
    badgeClass: 'bg-warning/10 text-warning border-warning/30',
  },
  reviewed: {
    icon: CheckCircle2,
    badgeClass: 'bg-success/10 text-success border-success/30',
  },
  no_diff: {
    icon: ShieldCheck,
    badgeClass: 'bg-primary/10 text-primary border-primary/30',
  },
  pending: {
    icon: Clock3,
    badgeClass: 'bg-primary/10 text-primary border-primary/30',
  },
  failed: {
    icon: XCircle,
    badgeClass: 'bg-destructive/10 text-destructive border-destructive/30',
  },
  rejected: {
    icon: XCircle,
    badgeClass: 'bg-muted text-muted-foreground border-border',
  },
  not_started: {
    icon: FileSearch,
    badgeClass: 'bg-muted/50 text-muted-foreground border-transparent',
  },
};

function IconButton({
  label,
  children,
  className,
  onClick,
  disabled,
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
  onClick?: () => void;
  disabled?: boolean;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className={cn('h-7 w-7 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11', className)}
          onClick={onClick}
          disabled={disabled}
          aria-label={label}
        >
          {children}
        </Button>
      </TooltipTrigger>
      <TooltipContent>{label}</TooltipContent>
    </Tooltip>
  );
}

export function ReviewStatusCell({
  status,
  reviewedAt,
  hasReport,
  onView,
  onRun,
  onCancel,
  labels,
  className,
  compact = false,
}: ReviewStatusCellProps) {
  const { t } = useTranslation();
  const normalizedStatus = status || 'not_started';
  const config = statusConfig[normalizedStatus] || statusConfig.not_started;
  const textKey = normalizedStatus in statusConfig ? normalizedStatus : 'not_started';
  const description = t(`review_cell.${textKey}.description`);
  const StatusIcon = config.icon;
  const canView = Boolean(onView) && (hasReport || normalizedStatus === 'diff_found' || normalizedStatus === 'reviewed' || normalizedStatus === 'no_diff');
  const canRun = Boolean(onRun) && (!status || normalizedStatus === 'not_started' || normalizedStatus === 'failed' || normalizedStatus === 'rejected');
  const canCancel = Boolean(onCancel) && (normalizedStatus === 'pending' || normalizedStatus === 'failed' || normalizedStatus === 'rejected');
  const cancelLabel = normalizedStatus === 'pending'
    ? labels?.cancel || 'Cancel review'
    : labels?.clear || 'Clear review status';

  return (
    <TooltipProvider delayDuration={150}>
      <div className={cn('flex items-center', !compact && 'min-w-[150px]', 'justify-start gap-1.5', className)}>
        <div className="min-w-0 space-y-1">
          <Badge
            variant="outline"
            title={compact ? (reviewedAt ? `${description} (${formatDate(reviewedAt)})` : description) : undefined}
            className={cn('h-6 gap-1.5 whitespace-nowrap px-2 font-medium shadow-none', config.badgeClass)}
          >
            {normalizedStatus === 'pending' ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <StatusIcon className="h-3 w-3" />
            )}
            {t(`review_cell.${textKey}.label`)}
          </Badge>
          {!compact && (
            <div className="max-w-[150px] truncate text-[11px] leading-none text-muted-foreground">
              {reviewedAt ? formatDate(reviewedAt) : description}
            </div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-0.5">
          {canView && (
            <IconButton
              label={labels?.view || (normalizedStatus === 'diff_found' ? 'Review differences' : 'View review report')}
              className={normalizedStatus === 'diff_found' ? 'text-warning hover:bg-warning/10 hover:text-warning' : undefined}
              onClick={onView}
            >
              <Eye className="h-3.5 w-3.5" />
            </IconButton>
          )}
          {canRun && (
            <IconButton
              label={labels?.run || 'Run review'}
              className="text-primary hover:bg-primary/5 hover:text-primary"
              onClick={onRun}
            >
              <RefreshCcw className="h-3.5 w-3.5" />
            </IconButton>
          )}
          {canCancel && (
            <IconButton
              label={cancelLabel}
              className="text-destructive hover:bg-destructive/5 hover:text-destructive"
              onClick={onCancel}
            >
              {normalizedStatus === 'pending' ? <X className="h-3.5 w-3.5" /> : <RotateCcw className="h-3.5 w-3.5" />}
            </IconButton>
          )}
        </div>
      </div>
    </TooltipProvider>
  );
}
