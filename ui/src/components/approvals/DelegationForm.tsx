import { useEffect, useState } from 'react';
import { addDays, endOfDay, format, isBefore, startOfDay } from 'date-fns';
import { CalendarIcon, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { Label } from '@/components/ui/label';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { approvalApi } from '@/lib/api';
import { ApprovalDelegate, ApprovalDelegateCreate, ApprovalDelegateUpdate } from '@/types';
import { getCurrentUser } from '@/utils/auth';

interface DelegationFormProps {
  delegation?: ApprovalDelegate | null;
  onSubmit: (data: ApprovalDelegateCreate | ApprovalDelegateUpdate) => void;
  onCancel: () => void;
  loading?: boolean;
}

interface DayFieldProps {
  id: string;
  label: string;
  value: Date;
  earliest: Date;
  onChange: (date: Date) => void;
}

function DayField({ id, label, value, earliest, onChange }: DayFieldProps) {
  const [open, setOpen] = useState(false);
  return (
    <div className="space-y-2">
      <Label id={`${id}-label`} htmlFor={id}>{label}</Label>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button
            id={id}
            type="button"
            variant="outline"
            aria-labelledby={`${id}-label ${id}`}
            className="w-full justify-start text-left font-normal"
          >
            <CalendarIcon className="mr-2 h-4 w-4" />
            {format(value, 'PPP')}
          </Button>
        </PopoverTrigger>
        <PopoverContent className="w-auto p-0" align="start">
          <Calendar
            mode="single"
            selected={value}
            defaultMonth={value}
            onSelect={(date) => {
              if (date) onChange(date);
              setOpen(false);
            }}
            disabled={(date) => isBefore(date, startOfDay(earliest))}
          />
        </PopoverContent>
      </Popover>
    </div>
  );
}

export function DelegationForm({ delegation, onSubmit, onCancel, loading }: DelegationFormProps) {
  const { t } = useTranslation();
  const [delegateId, setDelegateId] = useState('');
  const [firstDay, setFirstDay] = useState(() => (delegation ? new Date(delegation.start_date) : new Date()));
  const [lastDay, setLastDay] = useState(() =>
    delegation ? new Date(delegation.end_date) : addDays(new Date(), 7));
  const [isActive, setIsActive] = useState(delegation?.is_active ?? true);
  const [people, setPeople] = useState<Array<{ id: number; name: string; email: string }> | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (delegation) return;
    approvalApi.getApprovers().then(setPeople).catch(() => setLoadFailed(true));
  }, [delegation]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    // Whole days, in the user's time zone: the last day is included.
    const start = startOfDay(firstDay);
    const end = endOfDay(lastDay);
    const me = getCurrentUser();

    if (!delegation && (!delegateId || !me)) return setError(t('approvalDelegation.stand_in_required'));
    if (isBefore(end, start)) return setError(t('approvalDelegation.last_before_first'));
    if (isBefore(end, new Date())) return setError(t('approvalDelegation.last_day_passed'));
    setError('');

    const dates = { start_date: start.toISOString(), end_date: end.toISOString(), is_active: isActive };
    onSubmit(delegation ? dates : { approver_id: Number(me!.id), delegate_id: Number(delegateId), ...dates });
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="space-y-2">
        <Label htmlFor="delegation-stand-in">{t('approvalDelegation.stand_in')}</Label>
        {delegation ? (
          <p className="text-sm">{delegation.delegate?.name} ({delegation.delegate?.email})</p>
        ) : (
          <Select value={delegateId} onValueChange={setDelegateId} disabled={!people}>
            <SelectTrigger id="delegation-stand-in">
              <SelectValue placeholder={t('approvalDelegation.stand_in_placeholder')} />
            </SelectTrigger>
            <SelectContent>
              {people?.map((person) => (
                <SelectItem key={person.id} value={String(person.id)}>
                  {person.name} ({person.email})
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
        {loadFailed && <p role="alert" className="text-sm text-destructive">{t('approvalDelegation.people_load_failed')}</p>}
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <DayField
          id="delegation-first-day"
          label={t('approvalDelegation.first_day')}
          value={firstDay}
          earliest={new Date()}
          onChange={(date) => {
            setFirstDay(date);
            if (isBefore(lastDay, date)) setLastDay(date);
          }}
        />
        <DayField
          id="delegation-last-day"
          label={t('approvalDelegation.last_day')}
          value={lastDay}
          earliest={isBefore(firstDay, new Date()) ? new Date() : firstDay}
          onChange={setLastDay}
        />
      </div>

      {delegation && (
        <div className="flex items-center space-x-2">
          <Switch id="delegation-active" checked={isActive} onCheckedChange={setIsActive} />
          <Label htmlFor="delegation-active">{t('approvalDelegation.is_active')}</Label>
        </div>
      )}

      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}

      <div className="flex justify-end space-x-2">
        <Button type="button" variant="outline" onClick={onCancel}>{t('common.cancel')}</Button>
        <Button type="submit" disabled={loading}>
          {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
          {delegation ? t('approvalDelegation.save') : t('approvalDelegation.create')}
        </Button>
      </div>
    </form>
  );
}
