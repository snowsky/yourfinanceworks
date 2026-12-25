import { useCallback, useEffect, useState } from 'react';
import { differenceInCalendarDays, format } from 'date-fns';
import { Edit, Loader2, UserX } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle, AlertDialogTrigger,
} from '@/components/ui/alert-dialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { approvalApi } from '@/lib/api';
import { ApprovalDelegate } from '@/types';

interface ActiveDelegationsListProps {
  onEdit: (delegation: ApprovalDelegate) => void;
  onEnd: (delegationId: number) => void;
  loading?: boolean;
}

type Status = 'active' | 'scheduled' | 'finished' | 'ended';

const BADGE = { active: 'default', scheduled: 'outline', finished: 'secondary', ended: 'secondary' } as const;

function statusOf(delegation: ApprovalDelegate): Status {
  const now = new Date();
  if (!delegation.is_active) return 'ended';
  if (new Date(delegation.end_date) < now) return 'finished';
  if (new Date(delegation.start_date) > now) return 'scheduled';
  return 'active';
}

export function ActiveDelegationsList({ onEdit, onEnd, loading }: ActiveDelegationsListProps) {
  const { t } = useTranslation();
  const [delegations, setDelegations] = useState<ApprovalDelegate[] | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(() => {
    setFailed(false);
    approvalApi.getDelegations().then(setDelegations).catch(() => setFailed(true));
  }, []);
  useEffect(load, [load]);

  if (failed) {
    return (
      <div role="alert" className="flex flex-wrap items-center gap-3 rounded-lg border p-4">
        <span>{t('approvalDelegation.load_failed')}</span>
        <Button variant="outline" onClick={load}>{t('approvalDashboard.retry', 'Retry')}</Button>
      </div>
    );
  }

  if (!delegations) {
    return (
      <div role="status" className="flex items-center justify-center py-8">
        <Loader2 className="mr-2 h-6 w-6 animate-spin" />
        {t('approvalDelegation.loading')}
      </div>
    );
  }

  if (delegations.length === 0) {
    return (
      <div className="rounded-lg border border-dashed py-8 text-center">
        <p>{t('approvalDelegation.empty')}</p>
        <p className="mt-1 text-sm text-muted-foreground">{t('approvalDelegation.empty_hint')}</p>
      </div>
    );
  }

  return (
    <div className="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>{t('approvalDelegation.status')}</TableHead>
            <TableHead>{t('approvalDelegation.stand_in')}</TableHead>
            <TableHead>{t('approvalDelegation.first_day')}</TableHead>
            <TableHead>{t('approvalDelegation.last_day')}</TableHead>
            <TableHead>{t('approvalDelegation.length')}</TableHead>
            <TableHead className="text-right">{t('approvalDashboard.actions', 'Actions')}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {delegations.map((delegation) => {
            const status = statusOf(delegation);
            const start = new Date(delegation.start_date);
            const end = new Date(delegation.end_date);
            const name = delegation.delegate?.name ?? '';
            return (
              <TableRow key={delegation.id}>
                <TableCell>
                  <Badge variant={BADGE[status]}>{t(`approvalDelegation.state_${status}`)}</Badge>
                  {status === 'active' && differenceInCalendarDays(end, new Date()) === 0 && (
                    <p className="mt-1 text-xs text-muted-foreground">{t('approvalDelegation.last_day_today')}</p>
                  )}
                </TableCell>
                <TableCell>
                  <p className="font-medium">{name}</p>
                  <p className="text-sm text-muted-foreground">{delegation.delegate?.email}</p>
                </TableCell>
                <TableCell>{format(start, 'PP')}</TableCell>
                <TableCell>{format(end, 'PP')}</TableCell>
                <TableCell>
                  {t('approvalDelegation.days', { count: differenceInCalendarDays(end, start) + 1 })}
                </TableCell>
                <TableCell>
                  <div className="flex justify-end gap-2">
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={t('approvalDelegation.change_for', { name })}
                      onClick={() => onEdit(delegation)}
                      disabled={loading}
                    >
                      <Edit className="h-4 w-4" />
                    </Button>
                    {(status === 'active' || status === 'scheduled') && (
                      <AlertDialog>
                        <AlertDialogTrigger asChild>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={t('approvalDelegation.end_for', { name })}
                            disabled={loading}
                          >
                            <UserX className="h-4 w-4" />
                          </Button>
                        </AlertDialogTrigger>
                        <AlertDialogContent>
                          <AlertDialogHeader>
                            <AlertDialogTitle>{t('approvalDelegation.end_title')}</AlertDialogTitle>
                            <AlertDialogDescription>
                              {t('approvalDelegation.end_description', { name })}
                            </AlertDialogDescription>
                          </AlertDialogHeader>
                          <AlertDialogFooter>
                            <AlertDialogCancel>{t('common.cancel')}</AlertDialogCancel>
                            <AlertDialogAction onClick={() => onEnd(delegation.id)}>
                              {t('approvalDelegation.end')}
                            </AlertDialogAction>
                          </AlertDialogFooter>
                        </AlertDialogContent>
                      </AlertDialog>
                    )}
                  </div>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
