import React, { useState, useEffect } from 'react';
import { Plus, Trash2, Star, Loader2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { toast } from 'sonner';
import { useTranslation } from 'react-i18next';
import { useConfirm } from '@/components/ui/confirm-dialog';
import { crmApi, CrmContact } from '@/lib/api/crm';

const EMPTY_FORM = { name: '', email: '', phone: '', role: '', is_primary: false };

interface Props {
  clientId: number;
  onDirtyChange?: (dirty: boolean) => void;
}

export function CrmContactsPanel({ clientId, onDirtyChange }: Props) {
  const { t } = useTranslation();
  const { confirm, confirmDialog } = useConfirm();
  const [contacts, setContacts]     = useState<CrmContact[]>([]);
  const [loading, setLoading]       = useState(true);
  const [showForm, setShowForm]     = useState(false);
  const [saving, setSaving]         = useState(false);
  const [form, setForm]             = useState(EMPTY_FORM);
  const [loadFailed, setLoadFailed] = useState(false);

  const dirty = showForm && Object.values(form).some(Boolean);
  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);

  const load = async () => {
    setLoading(true);
    setLoadFailed(false);
    try {
      setContacts(await crmApi.contacts.list(clientId));
    } catch {
      setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, [clientId]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await crmApi.contacts.create({ ...form, client_id: clientId });
      setForm(EMPTY_FORM);
      setShowForm(false);
      await load();
    } catch {
      toast.error(t('editClient.contacts.createFailed'));
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (contact: CrmContact) => {
    const ok = await confirm({
      title: t('common.confirm_delete'),
      description: contact.name,
      confirmText: t('common.delete'),
      destructive: true,
    });
    if (!ok) return;
    const id = contact.id;
    try {
      await crmApi.contacts.delete(id);
      setContacts(prev => prev.filter(c => c.id !== id));
    } catch {
      toast.error(t('editClient.contacts.deleteFailed'));
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold">{t('editClient.contacts.title')}</h2>
          <p className="text-sm text-muted-foreground">{t('editClient.contacts.subtitle')}</p>
        </div>
        <Button size="sm" variant="outline" onClick={() => setShowForm(v => !v)}>
          {showForm ? t('common.cancel') : <><Plus className="w-4 h-4 mr-1" />{t('editClient.contacts.add')}</>}
        </Button>
      </div>

      {showForm && (
        <form onSubmit={handleCreate} className="rounded-lg border bg-muted/30 p-4 space-y-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="crm-name">{t('clientForm.name')} *</Label>
              <Input id="crm-name" required placeholder={t('editClient.contacts.namePlaceholder')}
                value={form.name} onChange={e => setForm(v => ({ ...v, name: e.target.value }))} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="crm-role">{t('editClient.contacts.role')}</Label>
              <Input id="crm-role" placeholder={t('editClient.contacts.rolePlaceholder')}
                value={form.role} onChange={e => setForm(v => ({ ...v, role: e.target.value }))} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="crm-email">{t('clientForm.email')}</Label>
              <Input id="crm-email" type="email" placeholder={t('clientForm.emailPlaceholder')}
                value={form.email} onChange={e => setForm(v => ({ ...v, email: e.target.value }))} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="crm-phone">{t('clientForm.phone')}</Label>
              <Input id="crm-phone" type="tel" placeholder={t('clientForm.phonePlaceholder')}
                value={form.phone} onChange={e => setForm(v => ({ ...v, phone: e.target.value }))} />
            </div>
          </div>
          <div className="flex items-center gap-2">
            <input type="checkbox" id="crm-primary" checked={form.is_primary}
              onChange={e => setForm(v => ({ ...v, is_primary: e.target.checked }))} />
            <Label htmlFor="crm-primary" className="cursor-pointer">{t('editClient.contacts.primaryContact')}</Label>
          </div>
          <div className="flex justify-end">
            <Button type="submit" size="sm" disabled={saving}>
              {saving && <Loader2 className="w-4 h-4 mr-1 animate-spin" />}
              {t('editClient.contacts.save')}
            </Button>
          </div>
        </form>
      )}

      {loading && (
        <div className="flex items-center gap-2 text-sm text-muted-foreground py-4">
          <Loader2 className="w-4 h-4 animate-spin" /> {t('common.loading')}
        </div>
      )}

      {loadFailed && (
        <div role="alert" className="flex flex-wrap items-center gap-3 py-4 text-sm text-muted-foreground">
          {t('editClient.contacts.loadFailed')}
          <Button size="sm" variant="outline" onClick={load}>{t('common.retry')}</Button>
        </div>
      )}

      {!loading && !loadFailed && contacts.length === 0 && (
        <p className="text-sm text-muted-foreground py-4">{t('editClient.contacts.empty')}</p>
      )}

      <div className="space-y-2">
        {contacts.map(c => (
          <div key={c.id} className="flex items-start justify-between rounded-lg border bg-card p-3">
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <span className="font-medium text-sm">{c.name}</span>
                {c.is_primary && (
                  <Badge variant="secondary" className="text-xs gap-1">
                    <Star className="w-3 h-3" /> {t('editClient.contacts.primary')}
                  </Badge>
                )}
                {c.role && <span className="text-xs text-muted-foreground">{c.role}</span>}
              </div>
              <div className="text-xs text-muted-foreground flex flex-wrap gap-x-3">
                {c.email && <span>{c.email}</span>}
                {c.phone && <span>{c.phone}</span>}
              </div>
            </div>
            <Button variant="ghost" size="icon" className="text-muted-foreground hover:text-destructive h-7 w-7"
              aria-label={t('common.delete')}
              onClick={() => handleDelete(c)}>
              <Trash2 className="w-3.5 h-3.5" />
            </Button>
          </div>
        ))}
      </div>
      {confirmDialog}
    </div>
  );
}
