import { formatTotals } from '@/lib/currency-totals';
import { useEffect, useRef, useState } from "react";
import * as Tabs from "@radix-ui/react-tabs";
import { useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ClientForm } from "@/components/clients/ClientForm";
import { clientApi, Client, ClientRecordResponse, ClientRecordUpdateRequest, crmApi, getErrorMessage, userApi } from "@/lib/api";
import { toast } from "sonner";
import { Loader2, ArrowLeft, CheckCircle2, Clock3, DollarSign, FileText, Plus } from "lucide-react";
import { ClientNotes } from "@/components/clients/ClientNotes";
import { ClientActivityFeed } from "@/components/clients/ClientActivityFeed";
import { CrmContactsPanel } from "@/components/clients/CrmContactsPanel";
import { useTranslation } from 'react-i18next';
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalCard, ProfessionalCardContent, ProfessionalCardHeader, ProfessionalCardTitle } from "@/components/ui/professional-card";
import { ProfessionalInput } from "@/components/ui/professional-input";
import { ProfessionalTextarea } from "@/components/ui/professional-textarea";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { PageHeader } from "@/components/ui/professional-layout";
import { usePlugins } from "@/contexts/PluginContext";
import { ShareButton } from "@/components/sharing/ShareButton";
import { useUnsavedChanges } from "@/hooks/useUnsavedChanges";
import type { User } from "@/types";

const BASE_TABS = ["Overview", "Details", "Activity", "Tasks"] as const;
type TabValue = "Overview" | "Details" | "Activity" | "Tasks" | "Contacts";

const STAGE_OPTIONS = [
  { value: "lead" },
  { value: "prospect" },
  { value: "quoted" },
  { value: "active_client" },
  { value: "at_risk" },
  { value: "inactive" },
];

const RELATIONSHIP_OPTIONS = [
  { value: "healthy" },
  { value: "needs_follow_up" },
  { value: "at_risk" },
  { value: "inactive" },
];

const TAB_PANEL = "rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 data-[state=inactive]:hidden";

const TASK_PRIORITY_OPTIONS = ["low", "medium", "high", "urgent"] as const;

function formatDateTime(value?: string | null) {
  if (!value) return "—";
  return new Date(value).toLocaleString();
}

// "Apr 2, 2026" rather than the ambiguous 4/2/2026
function formatShortDate(value: string) {
  return new Date(value).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function toLocalDateTimeInputValue(date: Date) {
  const offset = date.getTimezoneOffset();
  const localDate = new Date(date.getTime() - offset * 60_000);
  return localDate.toISOString().slice(0, 16);
}

// Server timestamps are UTC ISO strings; datetime-local inputs take local time.
function toDateTimeInputValue(value?: string | null) {
  return value ? toLocalDateTimeInputValue(new Date(value)) : "";
}

type RecordForm = {
  owner_user_id: string;
  stage: string;
  relationship_status: string;
  source: string;
  last_contact_at: string;
  next_follow_up_at: string;
};

function toRecordForm(client?: Client): RecordForm {
  return {
    owner_user_id: client?.owner_user_id ? String(client.owner_user_id) : "",
    stage: client?.stage || "active_client",
    relationship_status: client?.relationship_status || "healthy",
    source: client?.source || "",
    last_contact_at: toDateTimeInputValue(client?.last_contact_at),
    next_follow_up_at: toDateTimeInputValue(client?.next_follow_up_at),
  };
}

function toRecordPayload(changes: Partial<RecordForm>): ClientRecordUpdateRequest {
  const toIso = (value: string) => (value ? new Date(value).toISOString() : null);
  return {
    ...(changes.owner_user_id !== undefined && { owner_user_id: changes.owner_user_id ? Number(changes.owner_user_id) : null }),
    ...(changes.stage !== undefined && { stage: changes.stage }),
    ...(changes.relationship_status !== undefined && { relationship_status: changes.relationship_status }),
    ...(changes.source !== undefined && { source: changes.source || null }),
    ...(changes.last_contact_at !== undefined && { last_contact_at: toIso(changes.last_contact_at) }),
    ...(changes.next_follow_up_at !== undefined && { next_follow_up_at: toIso(changes.next_follow_up_at) }),
  };
}

const EMPTY_TASK = {
  title: "",
  description: "",
  due_date: "",
  priority: "medium",
  // null = not chosen yet, so the client's owner is suggested
  assigned_to_id: null as string | null,
};

function SummaryCard({
  title,
  value,
  description,
  icon,
}: {
  title: string;
  value: string;
  description: string;
  icon: React.ReactNode;
}) {
  return (
    <ProfessionalCard variant="elevated" className="p-0 sm:p-6">
      <ProfessionalCardContent className="p-5">
        {/* Icon shares the label row so the value gets the card's full width */}
        <div className="flex items-center justify-between gap-3">
          <p className="text-xs uppercase tracking-wide text-muted-foreground">{title}</p>
          <div className="shrink-0 rounded-xl bg-primary/10 p-2 text-primary" aria-hidden="true">{icon}</div>
        </div>
        <p className="mt-2 break-words text-2xl font-bold text-foreground">{value}</p>
        <p className="mt-1 text-sm text-muted-foreground">{description}</p>
      </ProfessionalCardContent>
    </ProfessionalCard>
  );
}

const EditClientPage = ({ clientId }: { clientId: number | null }) => {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { isPluginEnabled } = usePlugins();
  const queryClient = useQueryClient();
  const [activeTab, setActiveTab] = useState<TabValue>("Overview");
  // Tabs with their own forms stay mounted once opened, so drafts survive a tab change.
  const [openedTabs, setOpenedTabs] = useState<TabValue[]>([]);
  // Only what the user changed; everything else follows the server's copy.
  const [recordEdits, setRecordEdits] = useState<Partial<RecordForm>>({});
  const [taskForm, setTaskForm] = useState(EMPTY_TASK);
  const [activityNote, setActivityNote] = useState("");
  const [detailsDirty, setDetailsDirty] = useState(false);
  const [notesDirty, setNotesDirty] = useState(false);
  const [contactsDirty, setContactsDirty] = useState(false);

  const tabs: TabValue[] = [...BASE_TABS, ...(isPluginEnabled('crm') ? ['Contacts' as const] : [])];

  const { data: clientRecord, isLoading, error, refetch, isFetching } = useQuery<ClientRecordResponse, Error & { status?: number }>({
    queryKey: ['client-record', clientId],
    queryFn: () => clientApi.getClientRecord(clientId!),
    enabled: clientId !== null,
    refetchOnMount: 'always',
    retry: (failures, err) => err.status !== 404 && failures < 1,
  });
  const client = clientRecord?.client;

  const { data: users = [] } = useQuery<User[]>({
    queryKey: ['client-record-users'],
    queryFn: () => userApi.getUsers(),
    enabled: clientId !== null,
  });

  const savedRecord = toRecordForm(client);
  const recordForm: RecordForm = { ...savedRecord, ...recordEdits };
  const recordChanges = Object.fromEntries(
    Object.entries(recordEdits).filter(([field, value]) => value !== savedRecord[field as keyof RecordForm])
  ) as Partial<RecordForm>;
  const recordDirty = Object.keys(recordChanges).length > 0;
  // A field put back to its saved value is no longer an edit, so later server changes show.
  const editRecord = (changes: Partial<RecordForm>) => setRecordEdits((current) => Object.fromEntries(
    Object.entries({ ...current, ...changes }).filter(([field, value]) => value !== savedRecord[field as keyof RecordForm])
  ));

  const taskAssignee = taskForm.assigned_to_id ?? savedRecord.owner_user_id;
  const otherEditsDirty = recordDirty || notesDirty || contactsDirty
    || !!activityNote.trim() || !!taskForm.title.trim() || !!taskForm.description.trim();
  const { leave, unsavedDialog } = useUnsavedChanges(detailsDirty || otherEditsDirty, t('clientForm.unsavedDescription'));

  // Read when a save finishes: work may have started in another tab meanwhile.
  const otherEditsDirtyRef = useRef(otherEditsDirty);
  useEffect(() => {
    otherEditsDirtyRef.current = otherEditsDirty;
  }, [otherEditsDirty]);

  const changeTab = (tab: TabValue) => {
    setActiveTab(tab);
    setOpenedTabs((current) => (current.includes(tab) ? current : [...current, tab]));
  };

  const applyUpdatedClient = (updatedClient: Client) => {
    queryClient.setQueryData<ClientRecordResponse | undefined>(['client-record', clientId], (current) =>
      current && { ...current, client: { ...current.client, ...updatedClient } }
    );
    queryClient.invalidateQueries({ queryKey: ['client-record', clientId] });
    queryClient.invalidateQueries({ queryKey: ['clients'] });
  };

  const updateRecordMutation = useMutation({
    mutationFn: (changes: Partial<RecordForm>) => clientApi.updateClientRecord(clientId!, toRecordPayload(changes)),
    onSuccess: (updatedClient, saved) => {
      applyUpdatedClient(updatedClient);
      // Keep anything typed while the save was running.
      setRecordEdits((current) => Object.fromEntries(
        Object.entries(current).filter(([field, value]) => value !== saved[field as keyof RecordForm])
      ));
      toast.success(t('editClient.toasts.recordUpdated'));
    },
    onError: (err) => {
      toast.error(getErrorMessage(err, t));
    },
  });

  const createTaskMutation = useMutation({
    mutationFn: () => clientApi.createClientTask(clientId!, {
      title: taskForm.title,
      description: taskForm.description || null,
      due_date: new Date(taskForm.due_date).toISOString(),
      priority: taskForm.priority,
      assigned_to_id: Number(taskAssignee),
    }),
    onSuccess: () => {
      toast.success(t('editClient.toasts.taskCreated'));
      setTaskForm(EMPTY_TASK);
      queryClient.invalidateQueries({ queryKey: ['client-record', clientId] });
    },
    onError: (err) => {
      toast.error(getErrorMessage(err, t));
    },
  });

  const createActivityNoteMutation = useMutation({
    mutationFn: (note: string) => crmApi.createNoteForClient(clientId!, { note }),
    onSuccess: () => {
      toast.success(t('editClient.toasts.noteAdded'));
      setActivityNote("");
      queryClient.invalidateQueries({ queryKey: ['client-record', clientId] });
      queryClient.invalidateQueries({ queryKey: ['client-notes', clientId] });
    },
    onError: (err) => {
      toast.error(getErrorMessage(err, t));
    },
  });

  const markContactedMutation = useMutation({
    mutationFn: () => clientApi.updateClientRecord(clientId!, {
      last_contact_at: new Date().toISOString(),
    }),
    onSuccess: (updatedClient) => {
      applyUpdatedClient(updatedClient);
      setRecordEdits(({ last_contact_at: _replaced, ...rest }) => rest);
      toast.success(t('editClient.toasts.contacted'));
    },
    onError: (err) => {
      toast.error(getErrorMessage(err, t));
    },
  });

  const addActivityNote = () => {
    if (!activityNote.trim()) {
      toast.error(t('editClient.toasts.noteEmpty'));
      return;
    }

    createActivityNoteMutation.mutate(activityNote.trim());
  };

  const openFollowUpTask = (options?: {
    title?: string;
    description?: string;
    priority?: string;
  }) => {
    const dueDate = new Date();
    dueDate.setDate(dueDate.getDate() + 1);
    dueDate.setHours(9, 0, 0, 0);

    setTaskForm((current) => ({
      ...current,
      title: options?.title ?? current.title,
      description: options?.description ?? current.description,
      priority: options?.priority ?? current.priority,
      due_date: current.due_date || toLocalDateTimeInputValue(dueDate),
    }));
    changeTab("Tasks");
  };

  const handleCreateTaskFromActivity = (item: ClientRecordResponse["recent_activity"][number]) => {
    if (!client) return;

    if (item.type === "invoice_overdue") {
      openFollowUpTask({
        title: t('editClient.followUp.overdueTitle', {
          title: item.metadata?.number
            ? t('editClient.activity.invoiceRef', { number: item.metadata.number })
            : item.title.replace(" is overdue", ""),
        }),
        description: t('editClient.followUp.overdueDescription', { name: client.name }),
        priority: "high",
      });
      return;
    }

    if (item.type === "payment_received") {
      openFollowUpTask({
        title: t('editClient.followUp.paymentTitle', { name: client.name }),
        description: t('editClient.followUp.paymentDescription'),
        priority: "medium",
      });
      return;
    }

    if (item.type === "note_created") {
      openFollowUpTask({
        title: t('editClient.followUp.noteTitle', { name: client.name }),
        description: item.description || t('editClient.followUp.noteDescription'),
        priority: "medium",
      });
    }
  };

  if (isLoading) {
    return (
      <div role="status" className="h-full flex justify-center items-center">
        <Loader2 className="h-8 w-8 animate-spin mr-2" aria-hidden="true" />
        <p>{t('editClient.loadingClientData')}</p>
      </div>
    );
  }

  if (!client || !clientRecord) {
    const notFound = clientId === null || error?.status === 404;
    return (
      <div className="touch-targets h-full space-y-6 fade-in">
        <PageHeader
          title={t(notFound ? 'editClient.clientNotFound' : 'editClient.loadClientError')}
          description={t(notFound ? 'editClient.clientNotFoundDescription' : 'editClient.loadClientErrorDescription')}
          actions={
            <>
              <ProfessionalButton variant="outline" onClick={() => leave('/clients')} leftIcon={<ArrowLeft className="h-4 w-4" />}>
                {t('editClient.backToClients')}
              </ProfessionalButton>
              {!notFound && (
                <ProfessionalButton onClick={() => refetch()} loading={isFetching}>
                  {t('common.retry')}
                </ProfessionalButton>
              )}
            </>
          }
        />
      </div>
    );
  }

  const ownerName = (userId: number) => {
    const user = users.find((candidate) => Number(candidate.id) === userId);
    return user ? user.name || user.email : undefined;
  };

  return (
    <>
      <Tabs.Root
        value={activeTab}
        onValueChange={(value) => changeTab(value as TabValue)}
        className="touch-targets h-full space-y-6 sm:space-y-8 fade-in"
      >
        <PageHeader
          title={client.name}
          description={t('editClient.updateClientInformation')}
          actions={
            <>
              <ProfessionalButton variant="outline" size="sm" onClick={() => leave('/clients')} leftIcon={<ArrowLeft className="h-4 w-4" />}>
                {t('editClient.backToClients')}
              </ProfessionalButton>
              <ShareButton recordType="client" recordId={client.id} />
            </>
          }
        />

        <Tabs.List
          aria-label={t('editClient.editClient')}
          className="flex max-w-full overflow-x-auto sm:gap-1 border-b border-border"
        >
          {tabs.map((tab) => (
            <Tabs.Trigger
              key={tab}
              value={tab}
              className="shrink-0 border-b-2 border-transparent px-3 py-2.5 text-sm font-medium text-muted-foreground transition-colors duration-200 hover:border-border hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring data-[state=active]:border-primary data-[state=active]:text-primary sm:px-5"
            >
              {t(`editClient.tabs.${tab.toLowerCase()}`)}
            </Tabs.Trigger>
          ))}
        </Tabs.List>

        {/* Tab content */}
        <Tabs.Content value="Overview" className={TAB_PANEL}>
          <div className="space-y-8">
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
              <SummaryCard
                title={t('editClient.overview.outstanding')}
                value={formatTotals(clientRecord.client.outstanding_by_currency ?? { [client.preferred_currency || 'USD']: clientRecord.summary.total_outstanding })}
                description={
                  !clientRecord.summary.overdue_invoices_count
                    ? t('editClient.overview.noOverdueInvoices')
                    : clientRecord.summary.overdue_invoices_count === 1
                      ? t('editClient.overview.oneOverdueInvoice')
                      : t('editClient.overview.manyOverdueInvoices', { count: clientRecord.summary.overdue_invoices_count })
                }
                icon={<DollarSign className="h-5 w-5" />}
              />
              <SummaryCard
                title={t('editClient.overview.openInvoices')}
                value={String(clientRecord.summary.open_invoices_count)}
                description={t('editClient.overview.openInvoicesHint')}
                icon={<FileText className="h-5 w-5" />}
              />
              <SummaryCard
                title={t('editClient.overview.openTasks')}
                value={String(clientRecord.summary.open_tasks_count)}
                description={t('editClient.overview.openTasksHint')}
                icon={<CheckCircle2 className="h-5 w-5" />}
              />
              <SummaryCard
                title={t('editClient.overview.lastContact')}
                value={clientRecord.client.last_contact_at ? formatShortDate(clientRecord.client.last_contact_at) : t('editClient.overview.notSet')}
                description={
                  clientRecord.client.next_follow_up_at
                    ? t('editClient.overview.nextFollowUpOn', { date: formatShortDate(clientRecord.client.next_follow_up_at) })
                    : t('editClient.overview.nextFollowUpNone')
                }
                icon={<Clock3 className="h-5 w-5" />}
              />
            </div>

            <div className="grid gap-6 xl:grid-cols-[1.15fr_0.85fr]">
              <ProfessionalCard variant="elevated" className="p-0 sm:p-6">
                <ProfessionalCardHeader>
                  <ProfessionalCardTitle as="h2" className="text-xl">{t('editClient.overview.relationshipRecord')}</ProfessionalCardTitle>
                </ProfessionalCardHeader>
                <ProfessionalCardContent className="space-y-5">
                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="space-y-2">
                      <label htmlFor="client-owner" className="text-sm font-medium">{t('editClient.overview.owner')}</label>
                      <Select value={recordForm.owner_user_id || "unassigned"} onValueChange={(value) => editRecord({ owner_user_id: value === "unassigned" ? "" : value })}>
                        <SelectTrigger id="client-owner">
                          <SelectValue placeholder={t('editClient.overview.selectOwner')} />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="unassigned">{t('editClient.overview.unassigned')}</SelectItem>
                          {users.map((user) => (
                            <SelectItem key={user.id} value={String(user.id)}>
                              {user.name || user.email}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-2">
                      <label htmlFor="client-stage" className="text-sm font-medium">{t('editClient.overview.stage')}</label>
                      <Select value={recordForm.stage} onValueChange={(value) => editRecord({ stage: value })}>
                        <SelectTrigger id="client-stage">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {STAGE_OPTIONS.map((option) => (
                            <SelectItem key={option.value} value={option.value}>
                              {t(`editClient.stages.${option.value}`)}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-2">
                      <label htmlFor="client-relationshipstatus" className="text-sm font-medium">{t('editClient.overview.relationshipStatus')}</label>
                      <Select value={recordForm.relationship_status} onValueChange={(value) => editRecord({ relationship_status: value })}>
                        <SelectTrigger id="client-relationshipstatus">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          {RELATIONSHIP_OPTIONS.map((option) => (
                            <SelectItem key={option.value} value={option.value}>
                              {t(`editClient.relationshipStatuses.${option.value}`)}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>

                    <ProfessionalInput
                      label={t('editClient.overview.source')}
                      value={recordForm.source}
                      onChange={(event) => editRecord({ source: event.target.value })}
                      placeholder={t('editClient.overview.sourcePlaceholder')}
                    />

                    <ProfessionalInput
                      label={t('editClient.overview.lastContact')}
                      type="datetime-local"
                      value={recordForm.last_contact_at}
                      onChange={(event) => editRecord({ last_contact_at: event.target.value })}
                    />

                    <ProfessionalInput
                      label={t('editClient.overview.nextFollowUp')}
                      type="datetime-local"
                      value={recordForm.next_follow_up_at}
                      onChange={(event) => editRecord({ next_follow_up_at: event.target.value })}
                    />
                  </div>

                  <div className="flex justify-end">
                    <ProfessionalButton
                      variant="gradient"
                      onClick={() => updateRecordMutation.mutate(recordChanges)}
                      disabled={!recordDirty}
                      loading={updateRecordMutation.isPending}
                    >
                      {t('editClient.overview.saveRecord')}
                    </ProfessionalButton>
                  </div>
                </ProfessionalCardContent>
              </ProfessionalCard>

              <ProfessionalCard variant="elevated" className="p-0 sm:p-6">
                <ProfessionalCardHeader>
                  <ProfessionalCardTitle as="h2" className="text-xl">{t('editClient.overview.openTasks')}</ProfessionalCardTitle>
                </ProfessionalCardHeader>
                <ProfessionalCardContent className="space-y-4">
                  {clientRecord.open_tasks.length === 0 ? (
                    <p className="text-sm text-muted-foreground">{t('editClient.overview.noOpenTasks')}</p>
                  ) : (
                    clientRecord.open_tasks.map((task) => (
                      <div key={task.id} className="rounded-xl border border-border/50 bg-muted/20 p-4">
                        <div className="flex items-start justify-between gap-3">
                          <div>
                            <p className="text-sm font-semibold text-foreground">{task.title}</p>
                            <p className="mt-1 text-sm text-muted-foreground">{task.description || t('editClient.tasks.noDescription')}</p>
                          </div>
                          <span className="rounded-full bg-primary/10 px-2 py-1 text-xs font-medium text-primary">
                            {t(`editClient.tasks.priorities.${task.priority}`, { defaultValue: task.priority })}
                          </span>
                        </div>
                        <p className="mt-3 text-xs text-muted-foreground">
                          {t('editClient.tasks.due', { date: formatDateTime(task.due_date) })}
                        </p>
                      </div>
                    ))
                  )}
                </ProfessionalCardContent>
              </ProfessionalCard>
            </div>
          </div>
        </Tabs.Content>

        <Tabs.Content value="Details" forceMount={openedTabs.includes("Details") || undefined} className={TAB_PANEL}>
          <ClientForm
            client={client}
            isEdit
            onDirtyChange={setDetailsDirty}
            onCancel={() => leave('/clients')}
            // Stay here while other tabs still hold unsaved work.
            onSaved={() => { if (!otherEditsDirtyRef.current) navigate('/clients'); }}
          />
          <ClientNotes clientId={client.id} onDirtyChange={setNotesDirty} />
        </Tabs.Content>

        <Tabs.Content value="Activity" className={TAB_PANEL}>
          <ClientActivityFeed
            activity={clientRecord.recent_activity}
            newNote={activityNote}
            onNoteChange={setActivityNote}
            onAddNote={addActivityNote}
            lastContactAt={clientRecord.client.last_contact_at}
            onMarkContacted={() => markContactedMutation.mutate()}
            onCreateTaskFromActivity={handleCreateTaskFromActivity}
            submittingNote={createActivityNoteMutation.isPending}
            markingContacted={markContactedMutation.isPending}
            ownerName={ownerName}
          />
        </Tabs.Content>

        <Tabs.Content value="Tasks" className={TAB_PANEL}>
          <div className="space-y-6">
            <ProfessionalCard variant="elevated" className="p-0 sm:p-6">
              <ProfessionalCardHeader>
                <ProfessionalCardTitle as="h2" className="text-xl">{t('editClient.tasks.createTitle')}</ProfessionalCardTitle>
              </ProfessionalCardHeader>
              <ProfessionalCardContent className="space-y-4">
                <div className="grid gap-4 md:grid-cols-2">
                  <ProfessionalInput
                    label={t('editClient.tasks.title')}
                    value={taskForm.title}
                    onChange={(event) => setTaskForm((current) => ({ ...current, title: event.target.value }))}
                    placeholder={t('editClient.tasks.titlePlaceholder')}
                  />
                  <ProfessionalInput
                    label={t('editClient.tasks.dueDate')}
                    type="datetime-local"
                    value={taskForm.due_date}
                    onChange={(event) => setTaskForm((current) => ({ ...current, due_date: event.target.value }))}
                  />
                </div>

                <ProfessionalTextarea
                  label={t('editClient.tasks.description')}
                  value={taskForm.description}
                  onChange={(event) => setTaskForm((current) => ({ ...current, description: event.target.value }))}
                  placeholder={t('editClient.tasks.descriptionPlaceholder')}
                />

                <div className="grid gap-4 md:grid-cols-2">
                  <div className="space-y-2">
                    <label htmlFor="client-priority" className="text-sm font-medium">{t('editClient.tasks.priority')}</label>
                    <Select value={taskForm.priority} onValueChange={(value) => setTaskForm((current) => ({ ...current, priority: value }))}>
                      <SelectTrigger id="client-priority">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {TASK_PRIORITY_OPTIONS.map((option) => (
                          <SelectItem key={option} value={option}>
                            {t(`editClient.tasks.priorities.${option}`)}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-2">
                    <label htmlFor="client-assignto" className="text-sm font-medium">{t('editClient.tasks.assignTo')}</label>
                    <Select value={taskAssignee || "unassigned"} onValueChange={(value) => setTaskForm((current) => ({ ...current, assigned_to_id: value === "unassigned" ? "" : value }))}>
                      <SelectTrigger id="client-assignto">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="unassigned">{t('editClient.tasks.selectUser')}</SelectItem>
                        {users.map((user) => (
                          <SelectItem key={user.id} value={String(user.id)}>
                            {user.name || user.email}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <div className="flex justify-end">
                  <ProfessionalButton
                    variant="gradient"
                    leftIcon={<Plus className="h-4 w-4" />}
                    onClick={() => createTaskMutation.mutate()}
                    loading={createTaskMutation.isPending}
                    disabled={!taskForm.title.trim() || !taskForm.due_date || !taskAssignee}
                  >
                    {t('editClient.tasks.createTask')}
                  </ProfessionalButton>
                </div>
              </ProfessionalCardContent>
            </ProfessionalCard>

            <ProfessionalCard variant="elevated" className="p-0 sm:p-6">
              <ProfessionalCardHeader>
                <ProfessionalCardTitle as="h2" className="text-xl">{t('editClient.tasks.currentTitle')}</ProfessionalCardTitle>
              </ProfessionalCardHeader>
              <ProfessionalCardContent className="space-y-4">
                {clientRecord.open_tasks.length ? (
                  clientRecord.open_tasks.map((task) => (
                    <div key={task.id} className="rounded-xl border border-border/50 bg-muted/20 p-4">
                      <div className="flex items-start justify-between gap-3">
                        <div>
                          <p className="text-sm font-semibold">{task.title}</p>
                          <p className="mt-1 text-sm text-muted-foreground">{task.description || t('editClient.tasks.noDescription')}</p>
                        </div>
                        <span className="rounded-full bg-primary/10 px-2 py-1 text-xs font-medium text-primary">
                          {t(`editClient.tasks.priorities.${task.priority}`, { defaultValue: task.priority })}
                        </span>
                      </div>
                      <p className="mt-3 text-xs text-muted-foreground">{t('editClient.tasks.due', { date: formatDateTime(task.due_date) })}</p>
                    </div>
                  ))
                ) : (
                  <p className="text-sm text-muted-foreground">{t('editClient.tasks.none')}</p>
                )}
              </ProfessionalCardContent>
            </ProfessionalCard>
          </div>
        </Tabs.Content>

        {tabs.includes("Contacts") && (
          <Tabs.Content value="Contacts" forceMount={openedTabs.includes("Contacts") || undefined} className={TAB_PANEL}>
            <CrmContactsPanel clientId={client.id} onDirtyChange={setContactsDirty} />
          </Tabs.Content>
        )}
      </Tabs.Root>
      {unsavedDialog}
    </>
  );
};

const EditClient = () => {
  const { id } = useParams<{ id: string }>();
  // Keyed so one client's unsaved edits never carry over to another.
  return <EditClientPage key={id} clientId={id && /^\d+$/.test(id) ? Number(id) : null} />;
};

export default EditClient;
