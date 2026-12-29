import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ClientForm } from '@/components/clients/ClientForm';
import { PageHeader } from '@/components/ui/professional-layout';
import { useUnsavedChanges } from '@/hooks/useUnsavedChanges';

const NewClient = () => {
  const { t } = useTranslation();
  const [dirty, setDirty] = useState(false);
  const { leave, unsavedDialog } = useUnsavedChanges(dirty, t('clientForm.unsavedDescription'));

  return (
    <div className="touch-targets h-full space-y-6 fade-in">
      <PageHeader title={t('newClient.addNewClient')} description={t('newClient.createNewClientDescription')} />
      <ClientForm onDirtyChange={setDirty} onCancel={() => leave('/clients')} />
      {unsavedDialog}
    </div>
  );
};

export default NewClient;
