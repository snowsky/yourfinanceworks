import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { Clock, CreditCard, FileText, Filter, ListChecks, Loader2, StickyNote } from "lucide-react";

import { type ClientActivityItem } from "@/lib/api";
import { formatTotals } from "@/lib/currency-totals";
import {
  ProfessionalCard,
  ProfessionalCardContent,
  ProfessionalCardHeader,
  ProfessionalCardTitle,
} from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { ProfessionalTextarea } from "@/components/ui/professional-textarea";
import { Badge } from "@/components/ui/badge";

// `label` is a key under editClient.activity.filters
const ACTIVITY_TYPE_META: Record<string, { label: string; icon: React.ElementType; color: string }> = {
  note_created: { label: "notes", icon: StickyNote, color: "text-warning" },
  task_created: { label: "tasks", icon: ListChecks, color: "text-primary" },
  task_completed: { label: "tasks", icon: ListChecks, color: "text-success" },
  invoice_created: { label: "invoices", icon: FileText, color: "text-primary" },
  invoice_overdue: { label: "invoices", icon: FileText, color: "text-destructive" },
  payment_received: { label: "payments", icon: CreditCard, color: "text-success" },
  client_updated: { label: "clientRecord", icon: Clock, color: "text-muted-foreground" },
};

const FILTERS = ["all", "notes", "tasks", "invoices", "payments"] as const;

function formatWhen(value: string) {
  return new Date(value).toLocaleString();
}

function formatRelative(value: string, t: (key: string, options?: Record<string, unknown>) => string) {
  const date = new Date(value);
  const diffMs = Date.now() - date.getTime();
  const diffMinutes = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMinutes / 60);
  const diffDays = Math.floor(diffHours / 24);

  if (diffDays > 0) return t('editClient.activity.daysAgo', { count: diffDays });
  if (diffHours > 0) return t('editClient.activity.hoursAgo', { count: diffHours });
  if (diffMinutes > 0) return t('editClient.activity.minutesAgo', { count: diffMinutes });
  return t('editClient.activity.justNow');
}

function matchesFilter(item: ClientActivityItem, filter: string) {
  if (filter === "all") return true;
  if (filter === "notes") return item.type.startsWith("note");
  if (filter === "tasks") return item.type.startsWith("task");
  if (filter === "invoices") return item.type.startsWith("invoice");
  if (filter === "payments") return item.type.startsWith("payment");
  return true;
}

type Translate = (key: string, options?: Record<string, unknown>) => string;

// Changed record fields -> their label under editClient.overview
const RECORD_FIELD_LABELS: Record<string, string> = {
  owner_user_id: "owner",
  stage: "stage",
  relationship_status: "relationshipStatus",
  source: "source",
  last_contact_at: "lastContact",
  next_follow_up_at: "nextFollowUp",
};

type FieldChange = { from?: unknown; to?: unknown };

/** The server describes activity in English with raw codes; rebuild it from the metadata. */
function describeActivity(
  item: ClientActivityItem,
  t: Translate,
  ownerName?: (userId: number) => string | undefined,
): { title: string; description?: string | null } {
  const { number, amount, currency, status, changed_fields } = (item.metadata ?? {}) as Record<string, unknown>;

  if (item.type === "client_updated" && changed_fields && typeof changed_fields === "object") {
    const show = (field: string, value: unknown) => {
      if (value === null || value === undefined || value === "") return t("editClient.overview.notSet");
      if (field === "stage") return t(`editClient.stages.${value}`, { defaultValue: String(value) });
      if (field === "relationship_status") return t(`editClient.relationshipStatuses.${value}`, { defaultValue: String(value) });
      if (field === "owner_user_id") return ownerName?.(Number(value)) ?? `#${value}`;
      if (field.endsWith("_at")) return formatWhen(String(value));
      return String(value);
    };
    const changes = Object.entries(changed_fields as Record<string, FieldChange>);
    if (changes.length === 1 && changes[0][0] === "last_contact_at") {
      return {
        title: t("editClient.activity.contactLogged"),
        description: t("editClient.activity.lastContactUpdated", { date: show("last_contact_at", changes[0][1].to) }),
      };
    }
    return {
      title: t("editClient.activity.recordUpdated"),
      description: changes.map(([field, change]) => t("editClient.activity.change", {
        field: RECORD_FIELD_LABELS[field] ? t(`editClient.overview.${RECORD_FIELD_LABELS[field]}`) : field,
        from: show(field, change.from),
        to: show(field, change.to),
      })).join("\n"),
    };
  }

  if (item.type === "note_created") return { title: t("editClient.activity.noteAdded"), description: item.description };
  if (item.type === "payment_received") return { title: t("editClient.activity.paymentReceived"), description: item.description };
  if (item.type === "invoice_created" && number) {
    return {
      title: t("editClient.activity.invoiceCreated", { number }),
      description: t("editClient.activity.invoiceStatus", { status: t(`invoices.status.${status}`, { defaultValue: String(status) }) }),
    };
  }
  if (item.type === "invoice_overdue" && number) {
    return {
      title: t("editClient.activity.invoiceOverdue", { number }),
      description: t("editClient.activity.invoiceTotal", { amount: formatTotals({ [String(currency)]: Number(amount) }) }),
    };
  }
  return item;
}

interface ClientActivityFeedProps {
  activity: ClientActivityItem[];
  newNote: string;
  onNoteChange: (value: string) => void;
  onAddNote: () => void;
  lastContactAt?: string | null;
  onMarkContacted?: () => void;
  onCreateTaskFromActivity?: (item: ClientActivityItem) => void;
  submittingNote?: boolean;
  markingContacted?: boolean;
  ownerName?: (userId: number) => string | undefined;
}

export function ClientActivityFeed({
  activity,
  newNote,
  onNoteChange,
  onAddNote,
  lastContactAt,
  onMarkContacted,
  onCreateTaskFromActivity,
  submittingNote = false,
  markingContacted = false,
  ownerName,
}: ClientActivityFeedProps) {
  const { t } = useTranslation();
  const [activeFilter, setActiveFilter] = useState<string>("all");

  const filtered = useMemo(
    () => activity.filter((item) => matchesFilter(item, activeFilter)),
    [activity, activeFilter]
  );

  return (
    <ProfessionalCard className="w-full p-0 sm:p-6 backdrop-blur-sm bg-card/95 shadow-xl border-primary/10">
      <ProfessionalCardHeader className="pb-4 border-b border-border/50">
        <ProfessionalCardTitle as="h2" className="text-xl font-bold flex items-center gap-2">
          <Clock className="h-5 w-5 text-primary" />
          {t('editClient.activity.title')}
        </ProfessionalCardTitle>

        <div className="mt-4 space-y-3">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div className="space-y-1">
              <p className="text-sm text-muted-foreground">
                {t('editClient.activity.subtitle')}
              </p>
              <p className="text-xs text-muted-foreground">
                {t('editClient.activity.lastContacted', { date: lastContactAt ? formatWhen(lastContactAt) : t('editClient.overview.notSet') })}
              </p>
            </div>
            {onMarkContacted && (
              <ProfessionalButton
                size="sm"
                variant="outline"
                onClick={onMarkContacted}
                loading={markingContacted}
                leftIcon={<Clock className="h-4 w-4" />}
              >
                {t('editClient.activity.markContacted')}
              </ProfessionalButton>
            )}
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <Filter className="h-3.5 w-3.5 text-muted-foreground" />
            {FILTERS.map((filter) => (
              <button
                key={filter}
                type="button"
                aria-pressed={activeFilter === filter}
                onClick={() => setActiveFilter(filter)}
                className={`px-3 py-1.5 rounded-full text-xs font-medium transition-colors border ${
                  activeFilter === filter
                    ? "bg-primary text-primary-foreground border-primary shadow-sm"
                    : "bg-muted/50 text-muted-foreground border-border hover:bg-muted hover:border-primary/30"
                }`}
              >
                {t(`editClient.activity.filters.${filter}`)}
              </button>
            ))}
          </div>
        </div>
      </ProfessionalCardHeader>

      <ProfessionalCardContent className="pt-6 space-y-6">
        <div className="space-y-3 p-4 bg-muted/20 rounded-xl border border-border/50">
          <ProfessionalTextarea
            aria-label={t('clients.note_text')}
            placeholder={t('editClient.activity.notePlaceholder')}
            value={newNote}
            onChange={(e) => onNoteChange(e.target.value)}
            rows={2}
            variant="filled"
          />
          <div className="flex justify-end">
            <ProfessionalButton
              onClick={onAddNote}
              disabled={submittingNote || !newNote.trim()}
              size="sm"
              leftIcon={submittingNote ? <Loader2 className="h-4 w-4 animate-spin" /> : <StickyNote className="h-4 w-4" />}
            >
              {t('editClient.activity.addNote')}
            </ProfessionalButton>
          </div>
        </div>

        <div className="space-y-4">
          {filtered.length === 0 ? (
            <div className="rounded-xl border border-border/50 bg-muted/20 p-6 text-sm text-muted-foreground">
              {t('editClient.activity.empty')}
            </div>
          ) : (
            filtered.map((item) => {
              const known = ACTIVITY_TYPE_META[item.type];
              const meta = known || {
                label: item.type,
                icon: Clock,
                color: "text-muted-foreground",
              };
              const Icon = meta.icon;
              const { title, description } = describeActivity(item, t, ownerName);

              return (
                <div key={`${item.entity_type}-${item.entity_id}-${item.timestamp}`} className="flex gap-3 sm:gap-4">
                  <div className={`mt-1 self-start rounded-xl border border-border/50 bg-card p-3 ${meta.color}`}>
                    <Icon className="h-4 w-4" />
                  </div>
                  <div className="min-w-0 flex-1 rounded-xl border border-border/50 bg-muted/20 p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-foreground">{title}</p>
                        {description && (
                          <p className="mt-1 text-sm text-muted-foreground whitespace-pre-wrap break-words">{description}</p>
                        )}
                      </div>
                      <Badge variant="outline">{known ? t(`editClient.activity.filters.${meta.label}`) : meta.label}</Badge>
                    </div>

                    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      {item.actor_name && <span>{item.actor_name}</span>}
                      <span>{formatRelative(item.timestamp, t)}</span>
                      <span>{formatWhen(item.timestamp)}</span>
                    </div>

                    {onCreateTaskFromActivity &&
                      (item.type === "invoice_overdue" || item.type === "payment_received" || item.type === "note_created") && (
                        <div className="mt-4 flex justify-end">
                          <ProfessionalButton
                            size="sm"
                            variant="outline"
                            onClick={() => onCreateTaskFromActivity(item)}
                          >
                            {t('editClient.activity.createFollowUp')}
                          </ProfessionalButton>
                        </div>
                      )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      </ProfessionalCardContent>
    </ProfessionalCard>
  );
}
