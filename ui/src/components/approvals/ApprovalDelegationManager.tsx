import { useState } from 'react';
import { Plus } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { PageHeader } from '@/components/ui/professional-layout';
import { approvalApi } from '@/lib/api';
import { ApprovalDelegate, ApprovalDelegateCreate, ApprovalDelegateUpdate } from '@/types';
import { ActiveDelegationsList } from './ActiveDelegationsList';
import { DelegationForm } from './DelegationForm';

export function ApprovalDelegationManager() {
  const { t } = useTranslation();
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<ApprovalDelegate | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);

  const openForm = (delegation: ApprovalDelegate | null) => {
    setEditing(delegation);
    setShowForm(true);
  };

  // Shows the server's reason (such as overlapping dates) when it refuses.
  const run = async (action: () => Promise<unknown>, done: string) => {
    try {
      setLoading(true);
      await action();
      toast.success(done);
      setRefreshKey((key) => key + 1);
      setShowForm(false);
    } catch (error) {
      toast.error((error as Error)?.message || t('approvalDelegation.save_failed'));
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = (data: ApprovalDelegateCreate | ApprovalDelegateUpdate) =>
    editing
      ? run(() => approvalApi.updateDelegation(editing.id, data), t('approvalDelegation.updated'))
      : run(() => approvalApi.createDelegation(data as ApprovalDelegateCreate), t('approvalDelegation.created'));

  return (
    <div className="space-y-6">
      <PageHeader
        title={t('approvalDelegation.title')}
        description={t('approvalDelegation.description')}
        breadcrumbs={[
          { label: t('approvalDashboard.title'), href: '/approvals' },
          { label: t('approvalDelegation.title') },
        ]}
        actions={
          <Button onClick={() => openForm(null)}>
            <Plus className="mr-2 h-4 w-4" />
            {t('approvalDelegation.new')}
          </Button>
        }
      />

      <ActiveDelegationsList
        key={refreshKey}
        onEdit={openForm}
        onEnd={(id) => run(() => approvalApi.deleteDelegation(id), t('approvalDelegation.ended'))}
        loading={loading}
      />

      <Dialog open={showForm} onOpenChange={setShowForm}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{editing ? t('approvalDelegation.change') : t('approvalDelegation.new')}</DialogTitle>
            <DialogDescription>{t('approvalDelegation.form_description')}</DialogDescription>
          </DialogHeader>
          <DelegationForm
            delegation={editing}
            onSubmit={handleSubmit}
            onCancel={() => setShowForm(false)}
            loading={loading}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}
