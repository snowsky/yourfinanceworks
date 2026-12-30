import { useState, useEffect, useMemo, useRef } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Plus, Search, Filter, FileText, Loader2, Pencil, Trash2, Lock, RotateCcw, ChevronDown, ChevronUp, Upload, Copy, Grid3X3, List, Eye, Package, X, Tag, MoreHorizontal } from "lucide-react";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog";
import { Checkbox } from "@/components/ui/checkbox";
import { Collapsible, CollapsibleContent } from "@/components/ui/collapsible";
import { Link } from "react-router-dom";
import { invoiceApi, Invoice, api, INVOICE_STATUSES, type InvoiceSort, type InvoiceSortField } from "@/lib/api";
import { useNavigate } from 'react-router-dom';
import { toast } from "sonner";
import { Minus } from "lucide-react";
import { CurrencyDisplay } from "@/components/ui/currency-display";
import { formatCalendarDate, formatDate, cn } from '@/lib/utils';
import { canPerformActions } from "@/utils/auth";
import { usePermissionChecker } from "@/hooks/usePermissions";
import { useTranslation } from 'react-i18next';
import { InvoiceCard, getStatusConfig } from "@/components/invoices/InvoiceCard";
import { FeatureGate } from "@/components/FeatureGate";
import { ProfessionalCard } from "@/components/ui/professional-card";
import { ProfessionalButton } from "@/components/ui/professional-button";
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { settingsApi } from '@/lib/api';
import { ReviewDiffModal } from "@/components/ReviewDiffModal";
import { ReviewStatusCell } from "@/components/ReviewStatusCell";
import { Wand } from "lucide-react";
import { Pagination, PaginationContent, PaginationItem } from "@/components/ui/pagination";
import { useColumnVisibility, type ColumnDef } from "@/hooks/useColumnVisibility";
import { ShareButton } from "@/components/sharing/ShareButton";
import { Share2 } from "lucide-react";
import { ColumnPicker } from "@/components/ui/column-picker";
import { ContentSection } from "@/components/ui/professional-layout";

// Ordered by how much each column matters, so a narrow window scrolls the
// least important ones out of view first.
const INVOICE_COLUMNS: ColumnDef[] = [
  { key: 'select', label: '', essential: true },
  { key: 'id', label: 'common.id', defaultVisible: false },
  { key: 'invoice', label: 'invoices.table.invoice', essential: true },
  { key: 'client', label: 'invoices.table.client', essential: true },
  { key: 'status', label: 'invoices.table.status', essential: true },
  { key: 'due_date', label: 'invoices.table.due_date' },
  { key: 'total', label: 'invoices.table.total' },
  { key: 'total_paid', label: 'invoices.table.total_paid', defaultVisible: false },
  { key: 'outstanding_balance', label: 'invoices.table.outstanding' },
  { key: 'invoice_date', label: 'invoices.table.invoice_date' },
  { key: 'labels', label: 'common.labels' },
  { key: 'review', label: 'invoices.review.title' },
  { key: 'statement', label: 'invoices.table.statement', defaultVisible: false },
  { key: 'created_by', label: 'invoices.table.created_by', defaultVisible: false },
  { key: 'actions', label: 'invoices.table.actions', essential: true },
];

/**
 * The column hook saves every column on first view, so people who never chose
 * anything have the old "show all" set stored. Drop it so they get the new
 * defaults; keep it if they had hidden something.
 */
const dropUntouchedLegacyColumns = () => {
  const key = 'invoice-app-columns-invoices';
  try {
    const saved = JSON.parse(localStorage.getItem(key) || 'null');
    if (saved && !('total' in saved) && Object.values(saved).every((shown) => shown !== false)) {
      localStorage.removeItem(key);
    }
  } catch {
    // Unreadable preferences fall back to the defaults.
  }
};

const RECYCLE_BIN_CHECKS = 10;
const RECYCLE_BIN_CHECK_DELAY_MS = 2000;

const addOneCalendarMonth = (date: Date) => {
  const next = new Date(date);
  const originalDay = next.getDate();
  next.setMonth(next.getMonth() + 1);
  if (next.getDate() !== originalDay) {
    next.setDate(0);
  }
  return next;
};

const toDateInputValue = (date: Date) => {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
};

interface DeletedInvoice {
  id: number;
  number: string;
  amount: number;
  currency: string;
  due_date: string;
  status: string;
  client_id: number;
  deleted_at: string;
  deleted_by_username: string;
}

const Invoices = () => {
  const { t, i18n } = useTranslation();
  useState(dropUntouchedLegacyColumns);
  const { isVisible, toggle, reset, hiddenCount } = useColumnVisibility('invoices', INVOICE_COLUMNS);
  const pickerColumns = useMemo(() => INVOICE_COLUMNS.map((c) => ({ ...c, label: c.label && t(c.label) })), [t]);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchQuery, setSearchQuery] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedSearch(searchQuery), 300);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);
  const [currentTenantId, setCurrentTenantId] = useState<string | null>(null);
  const [showRecycleBin, setShowRecycleBin] = useState(false);
  const [deletedInvoices, setDeletedInvoices] = useState<DeletedInvoice[]>([]);
  const [recycleBinLoading, setRecycleBinLoading] = useState(false);
  const prevDeletedCount = useRef<number>(0);
  const [viewMode, setViewMode] = useState<'cards' | 'table'>(() => (window.innerWidth < 1024 ? 'cards' : 'table'));
  const [deleteModalOpen, setDeleteModalOpen] = useState(false);
  const [invoiceToDelete, setInvoiceToDelete] = useState<number | null>(null);
  const [permanentDeleteModalOpen, setPermanentDeleteModalOpen] = useState(false);
  const [invoiceToPermanentlyDelete, setInvoiceToPermanentlyDelete] = useState<number | null>(null);
  const [emptyRecycleBinModalOpen, setEmptyRecycleBinModalOpen] = useState(false);

  // Recycle bin pagination
  const [recycleBinCurrentPage, setRecycleBinCurrentPage] = useState(1);
  const [recycleBinPageSize] = useState(10);
  const [recycleBinTotalCount, setRecycleBinTotalCount] = useState(0);

  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [bulkDeleteModalOpen, setBulkDeleteModalOpen] = useState(false);

  // Review Mode State
  const [reviewModalOpen, setReviewModalOpen] = useState(false);
  const [selectedReviewInvoice, setSelectedReviewInvoice] = useState<Invoice | null>(null);
  const [isAcceptingReview, setIsAcceptingReview] = useState(false);
  const [isRejectingReview, setIsRejectingReview] = useState(false);
  const [isRetriggeringReview, setIsRetriggeringReview] = useState(false);

  const handleReviewClick = (invoice: Invoice) => {
    setSelectedReviewInvoice(invoice);
    setReviewModalOpen(true);
  };

  const handleAcceptReview = async () => {
    if (!selectedReviewInvoice) return;

    try {
      setIsAcceptingReview(true);
      await invoiceApi.acceptReview(selectedReviewInvoice.id);
      toast.success(t('invoices.review.accepted_success'));
      setReviewModalOpen(false);
      invalidateInvoices();
    } catch (error) {
      toast.error(t('invoices.review.accept_failed'));
    } finally {
      setIsAcceptingReview(false);
    }
  };

  const handleRejectReview = async () => {
    if (!selectedReviewInvoice) return;

    try {
      setIsRejectingReview(true);
      await invoiceApi.rejectReview(selectedReviewInvoice.id);
      toast.success(t('invoices.review.dismissed_success'));
      setReviewModalOpen(false);
      invalidateInvoices();
    } catch (error) {
      toast.error(t('invoices.review.dismiss_failed'));
    } finally {
      setIsRejectingReview(false);
    }
  };

  const handleRetriggerReview = async () => {
    if (!selectedReviewInvoice) return;

    try {
      setIsRetriggeringReview(true);
      await invoiceApi.reReview(selectedReviewInvoice.id);
      toast.success(t('invoices.review.retriggered_success'));
      setReviewModalOpen(false);
      invalidateInvoices();
    } catch (error) {
      toast.error(t('invoices.review.retrigger_failed'));
    } finally {
      setIsRetriggeringReview(false);
    }
  };

  // Effective permission gating: coarse role check AND per-component grant.
  // Once permission data loads, the per-component check refines the role-only
  // check so an admin restricted to viewer on invoices loses write access.
  const permissionChecker = usePermissionChecker();
  const canPerformAction =
    canPerformActions() &&
    (permissionChecker.isLoading ||
      permissionChecker.hasPermission("invoices", "user"));
  const [shareInvoiceId, setShareInvoiceId] = useState<number | null>(null);
  const [statusFilter, setStatusFilter] = useState("all");
  const [labelFilter, setLabelFilter] = useState("");
  const [bulkLabel, setBulkLabel] = useState("");
  const [newLabelValueById, setNewLabelValueById] = useState<Record<number, string>>({});

  // Pagination
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [sort, setSort] = useState<InvoiceSort | null>(null);

  // First click sorts high to low (newest, largest); the next one reverses it.
  const sortProps = (by: InvoiceSortField) => {
    const active = sort ?? { by: 'created_at', dir: 'desc' };
    return {
      sortable: true,
      sortDirection: active.by === by ? active.dir : null,
      onSort: () => {
        setSort({ by, dir: active.by === by && active.dir === 'desc' ? 'asc' : 'desc' });
        setPage(1);
      },
    };
  };

  // Fetch invoices via TanStack Query — eliminates N+1 manual refetches
  const { data: invoicesData, isLoading: loading, isFetching, isPlaceholderData, isError, refetch } = useQuery({
    queryKey: ['invoices', statusFilter, labelFilter, debouncedSearch, page, pageSize, sort, currentTenantId],
    queryFn: () => {
      const status = statusFilter !== "all" ? statusFilter : undefined;
      const skip = (page - 1) * pageSize;
      return invoiceApi.getInvoices(status, labelFilter || undefined, skip, pageSize, debouncedSearch || undefined, ...(sort ? [sort] : []));
    },
    // Keep the current rows up while the next ones load, but never across organizations.
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey.at(-1) === currentTenantId ? previous : undefined,
  });
  const invoices = invoicesData?.items ?? [];
  const totalInvoices = invoicesData?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(totalInvoices / pageSize));

  // Deleting the last rows of the last page leaves the page number past the end.
  useEffect(() => {
    if (invoicesData && !isPlaceholderData && page > totalPages) setPage(totalPages);
  }, [invoicesData, isPlaceholderData, page, totalPages]);

  // Fetch settings to get timezone
  const { data: settings } = useQuery({
    queryKey: ['settings'],
    queryFn: () => settingsApi.getSettings(),
    staleTime: 5 * 60 * 1000, // 5 minutes
    refetchOnWindowFocus: false,
  });

  // Get timezone from settings, default to UTC
  const timezone = settings?.timezone || 'UTC';

  const showDate = (value?: string) => formatCalendarDate(value, i18n?.resolvedLanguage, timezone);

  // Get current tenant ID to trigger refetch when organization switches
  const getCurrentTenantId = () => {
    try {
      const selectedTenantId = localStorage.getItem('selected_tenant_id');
      if (selectedTenantId) {
        return selectedTenantId;
      }
      const userStr = localStorage.getItem('user');
      if (userStr) {
        const user = JSON.parse(userStr);
        return user?.tenant_id?.toString();
      }
    } catch (e) {
      console.error('Error getting tenant ID:', e);
    }
    return null;
  };

  // Update tenant ID when it changes
  useEffect(() => {
    const updateTenantId = () => {
      const tenantId = getCurrentTenantId();
      if (tenantId !== currentTenantId) {
        console.log(`🔄 Invoices: Tenant ID changed from ${currentTenantId} to ${tenantId}`);
        setCurrentTenantId(tenantId);
      }
    };

    updateTenantId();

    // Listen for storage changes
    const handleStorageChange = () => {
      updateTenantId();
    };

    window.addEventListener('storage', handleStorageChange);
    return () => window.removeEventListener('storage', handleStorageChange);
  }, [currentTenantId]);

  useEffect(() => {
    if (!recycleBinLoading && deletedInvoices.length === 0 && showRecycleBin && prevDeletedCount.current > 0) {
      setShowRecycleBin(false);
    }
    prevDeletedCount.current = deletedInvoices.length;
  }, [deletedInvoices.length, recycleBinLoading, showRecycleBin]);

  useEffect(() => {
    if (showRecycleBin) {
      fetchDeletedInvoices();
    }
  }, [showRecycleBin, recycleBinCurrentPage]);

  const [isBulkLoading, setIsBulkLoading] = useState(false);
  const invalidateInvoices = () => queryClient.invalidateQueries({ queryKey: ['invoices'] });

  const fetchDeletedInvoices = async () => {
    try {
      setRecycleBinLoading(true);
      const skip = (recycleBinCurrentPage - 1) * recycleBinPageSize;
      const response = await invoiceApi.getDeletedInvoices(skip, recycleBinPageSize);
      setDeletedInvoices(response.items);
      setRecycleBinTotalCount(response.total);
    } catch (error) {
      console.error('Failed to fetch deleted invoices:', error);
      toast.error(t('recycleBin.failed_to_load_deleted_invoices'));
    } finally {
      setRecycleBinLoading(false);
    }
  };

  const handleDeleteInvoice = (invoiceId: number) => {
    setInvoiceToDelete(invoiceId);
    setDeleteModalOpen(true);
  };

  const confirmDeleteInvoice = async () => {
    if (!invoiceToDelete) return;

    try {
      await invoiceApi.deleteInvoice(invoiceToDelete);
      toast.success(t('invoices.delete_success'));
      setSelectedIds(prev => prev.filter(id => id !== invoiceToDelete));
      invalidateInvoices();
      // Refresh recycle bin if open
      if (showRecycleBin) {
        fetchDeletedInvoices();
      }
    } catch (error) {
      // Extract specific error message from API response
      let errorMessage = error instanceof Error ? error.message : t('invoices.delete_error');

      // Check if it's the linked expenses error and use translated version
      if (errorMessage.includes('linked expenses')) {
        errorMessage = t('invoices.delete_error_linked_expenses');
      }

      toast.error(errorMessage);
    } finally {
      setDeleteModalOpen(false);
      setInvoiceToDelete(null);
    }
  };

  const handleBulkDelete = () => {
    setBulkDeleteModalOpen(true);
  };

  const confirmBulkDelete = async () => {
    try {
      await invoiceApi.bulkDelete(selectedIds);
      toast.success(t('invoices.bulk_delete_success', { count: selectedIds.length }));
      setSelectedIds([]);
      invalidateInvoices();
      // Refresh recycle bin if open
      if (showRecycleBin) {
        // Reset to first page since total count may have changed
        setRecycleBinCurrentPage(1);
        await fetchDeletedInvoices();
      }
    } catch (error) {
      let errorMessage = error instanceof Error
        ? error.message
        : t('invoices.bulk_delete_failed');

      // Check if it's the linked expenses error and use translated version
      if (errorMessage.includes('linked expenses')) {
        errorMessage = t('invoices.delete_error_linked_expenses');
      }

      toast.error(errorMessage);
    } finally {
      setBulkDeleteModalOpen(false);
    }
  };

  const handleRestoreInvoice = async (invoiceId: number) => {
    try {
      await api.post(`/invoices/${invoiceId}/restore`, { new_status: 'draft' });
      toast.success(t('invoices.restore_success'));
      fetchDeletedInvoices();
      invalidateInvoices();
    } catch (error) {
      toast.error(t('invoices.restore_failed'));
    }
  };

  const handlePermanentDelete = (invoiceId: number) => {
    setInvoiceToPermanentlyDelete(invoiceId);
    setPermanentDeleteModalOpen(true);
  };

  const confirmPermanentDelete = async () => {
    if (!invoiceToPermanentlyDelete) return;

    try {
      await api.delete(`/invoices/${invoiceToPermanentlyDelete}/permanent`);
      toast.success(t('recycleBin.invoice_permanently_deleted'));
      fetchDeletedInvoices();
    } catch (error) {
      toast.error(t('invoices.permanent_delete_failed'));
    } finally {
      setPermanentDeleteModalOpen(false);
      setInvoiceToPermanentlyDelete(null);
    }
  };

  const handleEmptyRecycleBin = () => {
    setEmptyRecycleBinModalOpen(true);
  };

  // The server empties the bin in the background, so ask it until the bin is
  // really empty instead of assuming it finished.
  const reportWhenRecycleBinIsEmpty = async (deletedCount: number) => {
    const notify = (window as any).addAINotification;
    for (let check = 0; check < RECYCLE_BIN_CHECKS; check++) {
      await new Promise((resolve) => setTimeout(resolve, RECYCLE_BIN_CHECK_DELAY_MS));
      try {
        const { total } = await invoiceApi.getDeletedInvoices(0, 1);
        if (total === 0) {
          notify?.('success', t('recycleBin.deletion_completed_title'), t('recycleBin.deletion_completed', { count: deletedCount }));
          fetchDeletedInvoices();
          return;
        }
      } catch {
        // A failed check says nothing about the deletion; ask again.
      }
    }
    notify?.('warning', t('recycleBin.deletion_unconfirmed_title'), t('recycleBin.deletion_unconfirmed'));
    fetchDeletedInvoices();
  };

  const confirmEmptyRecycleBin = async () => {
    const addNotification = (window as any).addAINotification;
    try {
      const response = await api.post<{ message: string; deleted_count: number; status?: string }>('/invoices/recycle-bin/empty', {});

      // Show immediate notification
      toast.success(response.message || t('recycleBin.deletion_initiated', { count: response.deleted_count }));

      // Add bell notification for completion
      if (addNotification && response.status === 'processing') {
        addNotification(
          'info', 
          t('recycleBin.deletion_title'), 
          t('recycleBin.deletion_processing', { count: response.deleted_count })
        );

        void reportWhenRecycleBinIsEmpty(response.deleted_count);
      } else {
        // If not async, refresh immediately
        fetchDeletedInvoices();
      }
    } catch (error) {
      console.error('Failed to empty recycle bin:', error);
      toast.error(t('recycleBin.failed_to_empty_recycle_bin'));
    } finally {
      setEmptyRecycleBinModalOpen(false);
    }
  };

  const handleCloneInvoice = async (invoiceId: number) => {
    try {
      const newInvoice = await invoiceApi.cloneInvoice(invoiceId);
      const clonedAt = newInvoice.created_at ? new Date(newInvoice.created_at) : new Date();
      await invoiceApi.updateInvoice(newInvoice.id, {
        due_date: toDateInputValue(addOneCalendarMonth(clonedAt)),
      });
      toast.success(t('invoices.clone_success', { number: newInvoice.number }));
      invalidateInvoices();
      // Redirect to edit
      navigate(`/invoices/edit/${newInvoice.id}`);
    } catch (error) {
      toast.error(t('invoices.clone_failed'));
    }
  };

  const handleRunReview = async (invoiceId: number) => {
    try {
      await invoiceApi.reReview(invoiceId);
      toast.success(t('invoices.review.triggered'));
      invalidateInvoices();
    } catch (error: any) {
      toast.error(error?.message || t('invoices.review.trigger_failed'));
    }
  };

  const handleCancelReview = async (invoiceId: number) => {
    try {
      await invoiceApi.cancelReview(invoiceId);
      toast.success(t('invoices.review.cancelled'));
      invalidateInvoices();
    } catch (error: any) {
      toast.error(error?.message || t('invoices.review.cancel_failed'));
    }
  };

  const handleBulkRunReview = async () => {
    if (selectedIds.length === 0) return;

    try {
      setIsBulkLoading(true);
      const ids = selectedIds;
      const results = await Promise.allSettled(ids.map(id => invoiceApi.reReview(id)));
      const failedIds = ids.filter((_, i) => results[i].status === 'rejected');
      setSelectedIds(failedIds);
      if (failedIds.length === ids.length) {
        toast.error(t('invoices.review.bulk_trigger_failed'));
      } else if (failedIds.length > 0) {
        toast.warning(t('invoices.review.bulk_partial', { failed: failedIds.length, count: ids.length }));
      } else {
        toast.success(t('invoices.review.bulk_triggered', { count: ids.length }));
      }
      invalidateInvoices();
    } catch (error: any) {
      toast.error(error?.message || t('invoices.review.bulk_trigger_failed'));
    } finally {
      setIsBulkLoading(false);
    }
  };

  const handleToggleRecycleBin = () => {
    const willShow = !showRecycleBin;
    setShowRecycleBin(willShow);
    if (willShow) {
      setRecycleBinCurrentPage(1); // Opening triggers the load in the effect above
    }
  };

  const filteredInvoices = invoices;
  const selectedVisibleCount = filteredInvoices.filter(invoice => selectedIds.includes(invoice.id)).length;
  const selectedHiddenCount = selectedIds.length - selectedVisibleCount;
  const pendingReviewCount = invoicesData?.pending_review_total ?? 0;

  const renderReview = (invoice: Invoice) => (
    <ReviewStatusCell
      compact
      status={invoice.review_status}
      reviewedAt={invoice.reviewed_at}
      hasReport={Boolean(invoice.review_result)}
      onView={() => handleReviewClick(invoice)}
      onRun={canPerformAction ? () => handleRunReview(invoice.id) : undefined}
      onCancel={canPerformAction ? () => handleCancelReview(invoice.id) : undefined}
      labels={{
        view: t('invoices.review.view_report'),
        run: t('invoices.review.trigger'),
        cancel: t('invoices.review.cancel'),
        clear: t('invoices.review.clear_status'),
      }}
    />
  );

  return (
    <>
      <div className="h-full space-y-8 fade-in dashboard-highlight-mode dashboard-shell">
        {/* Hero Header */}
        <div className="dashboard-highlight-block dashboard-highlight-block-primary dashboard-hero bg-gradient-to-r from-primary/10 via-primary/5 to-transparent rounded-2xl border border-primary/20 p-6 md:p-7 backdrop-blur-sm">
          <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
            <div className="space-y-2 flex-1">
              <h1 className="text-3xl md:text-4xl font-bold tracking-tight leading-tight">{t('invoices.title')}</h1>
              <p className="text-muted-foreground text-sm md:text-base max-w-2xl">{t('invoices.description')}</p>
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <Badge variant="outline" className="bg-primary/10 text-primary border-primary/25">
                  {t('common.total')}: {totalInvoices}
                </Badge>
                <Badge variant="outline" className="bg-warning/10 text-warning border-warning/20">
                  {t('invoices.review.title')}: {pendingReviewCount}
                </Badge>
              </div>
            </div>
            <div className="flex gap-3 items-center flex-wrap xl:justify-end">
                <ProfessionalButton
                  variant="outline"
                  size="default"
                  onClick={invalidateInvoices}
                  className="whitespace-nowrap"
                  disabled={isFetching}
                >
                  <RotateCcw className={`h-4 w-4 ${isFetching ? 'animate-spin' : ''}`} />
                  {t('common.refresh')}
                </ProfessionalButton>
                {canPerformAction && <>
                <ProfessionalButton
                  variant="outline"
                  size="default"
                  onClick={handleToggleRecycleBin}
                  className="whitespace-nowrap"
                >
                  <Trash2 className="h-4 w-4" />
                  {t('recycleBin.title')}
                  {showRecycleBin ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
                </ProfessionalButton>
                <div className="flex gap-1">
                  <ProfessionalButton asChild variant="gradient" size="default" className="shadow-lg">
                    <Link to="/invoices/new">
                      <Plus className="h-4 w-4" />
                      {t('invoices.new_invoice')}
                    </Link>
                  </ProfessionalButton>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <ProfessionalButton variant="gradient" size="icon" className="shadow-lg" aria-label={t('invoices.more_create_options')}>
                        <ChevronDown className="h-4 w-4" />
                      </ProfessionalButton>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end" className="w-56">
                      <DropdownMenuItem asChild>
                        <Link to="/invoices/new-manual" className="flex items-center w-full cursor-pointer">
                          <FileText className="mr-2 h-4 w-4" />
                          <div className="flex flex-col">
                            <span>{t('invoices.create_manually')}</span>
                            <span className="text-xs text-muted-foreground">
                              {t('invoices.create_manually_hint')}
                            </span>
                          </div>
                        </Link>
                      </DropdownMenuItem>
                      <FeatureGate
                        feature="ai_invoice"
                        expiredFallback={
                          <DropdownMenuItem asChild>
                            <Link to="/settings?tab=license" className="flex items-center w-full cursor-pointer">
                              <Lock className="mr-2 h-4 w-4" />
                              <div className="flex flex-col">
                                <span>{t('invoices.import_from_pdf')}</span>
                                <span className="text-xs text-muted-foreground">
                                  {t('invoices.import_license_expired_hint')}
                                </span>
                              </div>
                            </Link>
                          </DropdownMenuItem>
                        }
                      >
                        <DropdownMenuItem asChild>
                          <Link to="/invoices/new" className="flex items-center w-full cursor-pointer">
                            <Upload className="mr-2 h-4 w-4" />
                            <div className="flex flex-col">
                              <span>{t('invoices.import_from_pdf')}</span>
                              <span className="text-xs text-muted-foreground">
                                {t('invoices.import_from_pdf_hint')}
                              </span>
                            </div>
                          </Link>
                        </DropdownMenuItem>
                      </FeatureGate>
                      <DropdownMenuItem asChild>
                        <Link to="/inventory/new-inventory" className="flex items-center w-full cursor-pointer">
                          <Package className="mr-2 h-4 w-4" />
                          <div className="flex flex-col">
                            <span>{t('invoices.create_with_inventory')}</span>
                            <span className="text-xs text-muted-foreground">
                              {t('invoices.create_with_inventory_hint')}
                            </span>
                          </div>
                        </Link>
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
                </>}
              </div>
          </div>
        </div>

        <Collapsible open={showRecycleBin} onOpenChange={setShowRecycleBin}>
          <CollapsibleContent>
            <ProfessionalCard className="slide-in mb-8 border-l-4 border-l-destructive overflow-hidden dashboard-highlight-block dashboard-highlight-block-primary" variant="elevated">
              <div className="absolute top-0 right-0 w-40 h-40 bg-destructive/5 rounded-full -mr-20 -mt-20 blur-3xl"></div>
              <div className="relative space-y-6">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-4">
                    <div className="p-3 rounded-xl bg-destructive/10 border border-destructive/20">
                      <Trash2 className="h-6 w-6 text-destructive" />
                    </div>
                    <div>
                      <h3 className="font-bold text-xl text-foreground">{t('recycleBin.title')}</h3>
                      <p className="text-sm text-muted-foreground">
                        {recycleBinTotalCount} {t('recycleBin.items')} • {t('recycleBin.recover_hint')}
                      </p>
                    </div>
                  </div>
                  {deletedInvoices.length > 0 && canPerformAction && (
                    <ProfessionalButton
                      variant="destructive"
                      size="default"
                      onClick={handleEmptyRecycleBin}
                    >
                      <Trash2 className="h-4 w-4" />
                      {t('recycleBin.empty_recycle_bin')}
                    </ProfessionalButton>
                  )}
                </div>
                <div className="rounded-xl border border-border/50 overflow-hidden shadow-sm">
                  <Table>
                    <TableHeader>
                      <TableRow className="bg-gradient-to-r from-muted/50 to-muted/30 hover:bg-gradient-to-r hover:from-muted/50 hover:to-muted/30">
                        <TableHead className="font-bold text-foreground">{t('recycleBin.invoice')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('recycleBin.amount')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('recycleBin.status')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('recycleBin.deleted_at')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('recycleBin.deleted_by')}</TableHead>
                        <TableHead className="w-[100px] font-bold text-foreground text-right">{t('recycleBin.actions')}</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {recycleBinLoading ? (
                        <TableRow>
                          <TableCell colSpan={6} className="h-24 text-center">
                            <div className="flex justify-center items-center gap-2">
                              <Loader2 className="h-5 w-5 animate-spin text-primary" />
                              <span className="text-muted-foreground">{t('recycleBin.loading_deleted_invoices')}</span>
                            </div>
                          </TableCell>
                        </TableRow>
                      ) : deletedInvoices.length > 0 ? (
                        deletedInvoices.map((invoice) => (
                          <TableRow key={invoice.id} className="hover:bg-muted/60 transition-all duration-200 border-b border-border/30">
                            <TableCell className="font-semibold text-foreground">
                              <span className="inline-flex items-center gap-2">
                                <FileText className="h-4 w-4 text-primary/60" />
                                {invoice.number}
                              </span>
                            </TableCell>
                            <TableCell className="font-semibold text-foreground">
                              <CurrencyDisplay amount={invoice.amount} currency={invoice.currency} />
                            </TableCell>
                            <TableCell>
                              <Badge variant="outline" className="font-medium">
                                {t(`invoices.status.${invoice.status}`)}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-muted-foreground text-sm">{formatDate(invoice.deleted_at)}</TableCell>
                            <TableCell className="text-muted-foreground text-sm">{invoice.deleted_by_username || t('recycleBin.unknown')}</TableCell>
                            <TableCell>
                              <div className="flex gap-2 justify-end">
                                <ProfessionalButton
                                  variant="ghost"
                                  size="icon-sm"
                                  onClick={() => handleRestoreInvoice(invoice.id)}
                                  title={t('recycleBin.restore_invoice')}
                                  aria-label={t('recycleBin.restore_invoice')}
                                  className="hover:bg-success/10 hover:text-success"
                                >
                                  <RotateCcw className="h-4 w-4" />
                                </ProfessionalButton>
                                <ProfessionalButton
                                  variant="ghost"
                                  size="icon-sm"
                                  onClick={() => handlePermanentDelete(invoice.id)}
                                  title={t('recycleBin.permanently_delete')}
                                  aria-label={t('recycleBin.permanently_delete')}
                                  className="hover:bg-destructive/10 hover:text-destructive"
                                >
                                  <Trash2 className="h-4 w-4" />
                                </ProfessionalButton>
                              </div>
                            </TableCell>
                          </TableRow>
                        ))
                      ) : (
                        <TableRow>
                          <TableCell colSpan={6} className="h-32 text-center">
                            <div className="flex flex-col items-center justify-center gap-3">
                              <div className="p-4 rounded-full bg-muted/50">
                                <Trash2 className="h-8 w-8 text-muted-foreground/50" />
                              </div>
                              <p className="text-muted-foreground font-medium">{t('recycleBin.recycle_bin_empty')}</p>
                            </div>
                          </TableCell>
                        </TableRow>
                      )}
                    </TableBody>
                  </Table>
                  {Math.ceil(recycleBinTotalCount / recycleBinPageSize) > 1 && (
                    <div className="mt-4">
                      <Pagination>
                        <PaginationContent>
                          <PaginationItem>
                            <ProfessionalButton variant="outline" size="sm" disabled={recycleBinCurrentPage === 1}
                              onClick={() => setRecycleBinCurrentPage(prev => Math.max(1, prev - 1))}
                              >{t('common.previous')}</ProfessionalButton>
                          </PaginationItem>
                          {Array.from({ length: Math.min(5, Math.ceil(recycleBinTotalCount / recycleBinPageSize)) }, (_, i) => {
                            let pageNum = recycleBinCurrentPage;
                            const totalPages = Math.ceil(recycleBinTotalCount / recycleBinPageSize);
                            if (totalPages <= 5) pageNum = i + 1;
                            else if (recycleBinCurrentPage <= 3) pageNum = i + 1;
                            else if (recycleBinCurrentPage >= totalPages - 2) pageNum = totalPages - 4 + i;
                            else pageNum = recycleBinCurrentPage - 2 + i;

                            return (
                              <PaginationItem key={pageNum}>
                                <ProfessionalButton size="sm" variant={recycleBinCurrentPage === pageNum ? "default" : "outline"}
                                  onClick={() => setRecycleBinCurrentPage(pageNum)}
                                  aria-current={recycleBinCurrentPage === pageNum ? "page" : undefined}
                                >
                                  {pageNum}
                                </ProfessionalButton>
                              </PaginationItem>
                            );
                          })}
                          <PaginationItem>
                            <ProfessionalButton variant="outline" size="sm" disabled={recycleBinCurrentPage >= Math.ceil(recycleBinTotalCount / recycleBinPageSize)}
                              onClick={() => setRecycleBinCurrentPage(prev => Math.min(Math.ceil(recycleBinTotalCount / recycleBinPageSize), prev + 1))}
                              >{t('common.next')}</ProfessionalButton>
                          </PaginationItem>
                        </PaginationContent>
                      </Pagination>
                    </div>
                  )}
                </div>
              </div>
            </ProfessionalCard>
          </CollapsibleContent>
        </Collapsible>

        <ProfessionalCard className="slide-in dashboard-highlight-block dashboard-highlight-block-primary p-4 sm:p-6" variant="elevated">
          <ContentSection
            title={t('invoices.invoice_list')}
            className="space-y-6 dashboard-section rounded-2xl sm:p-2"
            headerClassName="dashboard-section-header"
            titleClassName="dashboard-section-title"
            descriptionClassName="dashboard-section-description"
          >
            <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-4 pb-6 border-b border-border/50">
              <div className="flex flex-col sm:flex-row sm:flex-wrap gap-3 sm:items-center">
                {/* Search */}
                <div className="relative w-full sm:w-auto">
                  <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                  <Input
                    placeholder={t('invoices.search_placeholder')}
                    className="pl-9 w-full sm:w-[240px] h-10 rounded-lg border-border/50 bg-muted/30 focus:bg-background transition-colors"
                    value={searchQuery}
                    aria-label={t("invoices.search_placeholder")}
                    onChange={(e) => { setSearchQuery(e.target.value); setPage(1); }}
                  />
                </div>

                {/* Status Filter */}
                <div className="flex items-center gap-2">
                  <Filter className="h-4 w-4 text-muted-foreground" />
                  <Select
                    value={statusFilter}
                    onValueChange={(value) => {
                      setStatusFilter(value);
                      setPage(1);
                    }}
                  >
                    <SelectTrigger aria-label={t("invoices.filter_by_status")} className="w-full sm:w-[170px] h-10 rounded-lg border-border/50 bg-muted/30">
                      <SelectValue placeholder={t('invoices.filter_by_status')} />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">{t('invoices.all_statuses')}</SelectItem>
                      {INVOICE_STATUSES.map((status) => (
                        <SelectItem key={status} value={status}>
                          {t(`invoices.status.${status}`)}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                {/* Label Filter */}
                <div className="relative w-full sm:w-auto">
                  <Tag className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
                  <Input
                    placeholder={t('invoices.filter_by_label')}
                    className="pl-9 w-full sm:w-[150px] h-10 rounded-lg border-border/50 bg-muted/30 focus:bg-background transition-colors"
                    value={labelFilter}
                    aria-label={t("invoices.filter_by_label")}
                    onChange={(e) => { setLabelFilter(e.target.value); setPage(1); }}
                  />
                  {labelFilter && (
                    <button
                      type="button"
                      aria-label={t('invoices.clear_label_filter')}
                      className="absolute right-1 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded text-muted-foreground hover:text-foreground"
                      onClick={() => { setLabelFilter(''); setPage(1); }}
                    >
                      <X className="w-4 h-4" />
                    </button>
                  )}
                </div>
              </div>

              <div className="flex items-center gap-3 flex-wrap justify-end xl:ml-auto">
                {/* Page Size */}
                <div className="flex items-center gap-2">
                  <span className="text-sm text-muted-foreground">{t('common.page_size')}</span>
                  <Select value={String(pageSize)} onValueChange={(v) => { setPageSize(Number(v)); setPage(1); }}>
                    <SelectTrigger aria-label={t("common.page_size")} className="w-[100px] h-10 rounded-lg border-border/50 bg-muted/30">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {[10, 20, 50, 100].map(n => (
                        <SelectItem key={n} value={String(n)}>{n}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                {/* View Mode Toggle */}
                <div className="flex border border-border/50 rounded-lg p-1 bg-muted/30 shadow-sm">
                  <ProfessionalButton
                    variant={viewMode === 'cards' ? 'default' : 'ghost'}
                    size="icon-sm"
                    aria-label={t('invoices.card_view')}
                    aria-pressed={viewMode === 'cards'}
                    onClick={() => setViewMode('cards')}
                    className="rounded-md h-11 w-11"
                  >
                    <Grid3X3 className="h-4 w-4" />
                  </ProfessionalButton>
                  <ProfessionalButton
                    variant={viewMode === 'table' ? 'default' : 'ghost'}
                    size="icon-sm"
                    aria-label={t('invoices.table_view')}
                    aria-pressed={viewMode === 'table'}
                    onClick={() => setViewMode('table')}
                    className="rounded-md h-11 w-11"
                  >
                    <List className="h-4 w-4" />
                  </ProfessionalButton>
                </div>
                {viewMode === 'table' && (
                  <ColumnPicker columns={pickerColumns} isVisible={isVisible} onToggle={toggle} onReset={reset} hiddenCount={hiddenCount} />
                )}
              </div>
            </div>

            {/* Bulk actions bar */}
            {selectedIds.length > 0 && (
              <div className="dashboard-highlight-item flex flex-col md:flex-row items-center justify-between p-4 bg-gradient-to-r from-primary/10 to-primary/5 border border-primary/30 rounded-xl shadow-sm gap-4 slide-in">
                <div className="flex items-center gap-3">
                  <div role="status" className="text-sm text-foreground">
                    <div className="whitespace-nowrap font-bold">{t('invoices.selected', { count: selectedIds.length })}</div>
                    {selectedHiddenCount > 0 && (
                      <div className="text-warning">{t('invoices.selected_not_shown', { count: selectedHiddenCount })}</div>
                    )}
                  </div>
                  <ProfessionalButton
                    variant="ghost"
                    size="sm"
                    onClick={() => setSelectedIds([])}
                    className="h-8 text-xs hover:bg-primary/10 transition-colors"
                  >
                    {t('invoices.clear_selection')}
                  </ProfessionalButton>
                </div>

                <div className="flex flex-wrap items-center gap-3 w-full md:w-auto justify-end">
                  <div className="relative group flex-1 md:flex-initial min-w-[200px]">
                    <Tag className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground" />
                    <Input
                      placeholder={t('invoices.bulk_label_placeholder')}
                      aria-label={t('invoices.bulk_label_placeholder')}
                      value={bulkLabel}
                      onChange={(e) => setBulkLabel(e.target.value)}
                      className="pl-8 h-9 text-sm border-primary/20 focus:border-primary/40 bg-background/50"
                    />
                  </div>

                  <div className="flex items-center gap-1.5">
                    <ProfessionalButton
                      variant="outline"
                      size="sm"
                      disabled={!canPerformAction || !bulkLabel.trim()}
                      onClick={async () => {
                        try {
                          await invoiceApi.bulkLabels(selectedIds, 'add', bulkLabel.trim());
                          invalidateInvoices();
                          setSelectedIds([]);
                          setBulkLabel('');
                          toast.success(t('invoices.labels_added'));
                        } catch (e: any) {
                          toast.error(e?.message || t('invoices.labelAddFailed'));
                        }
                      }}
                      className="h-9 px-3 gap-1.5"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      {t('invoices.bulk_label_add')}
                    </ProfessionalButton>

                    <ProfessionalButton
                      variant="outline"
                      size="sm"
                      disabled={!canPerformAction || !bulkLabel.trim()}
                      onClick={async () => {
                        try {
                          await invoiceApi.bulkLabels(selectedIds, 'remove', bulkLabel.trim());
                          invalidateInvoices();
                          setSelectedIds([]);
                          setBulkLabel('');
                          toast.success(t('invoices.labels_removed'));
                        } catch (e: any) {
                          toast.error(e?.message || t('invoices.labelRemoveFailed'));
                        }
                      }}
                      className="h-9 px-3 gap-1.5"
                    >
                      <Minus className="h-3.5 w-3.5" />
                      {t('invoices.bulk_label_remove')}
                    </ProfessionalButton>
                  </div>

                  <div className="w-px h-6 bg-primary/10 hidden md:block mx-1"></div>

                  <ProfessionalButton
                    variant="outline"
                    size="sm"
                    onClick={handleBulkRunReview}
                    disabled={!canPerformAction || isBulkLoading}
                    className="h-9 px-3 gap-1.5 shadow-sm border-primary/20 bg-primary/5 hover:bg-primary/10 text-primary"
                  >
                    <Wand className="w-3.5 h-3.5" />
                    {t('invoices.review.trigger')}
                  </ProfessionalButton>

                  <ProfessionalButton
                    variant="destructive"
                    size="sm"
                    onClick={handleBulkDelete}
                    disabled={!canPerformAction}
                    className="h-9 px-3 gap-1.5 shadow-sm"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    {t('invoices.delete_selected')}
                  </ProfessionalButton>
                </div>
              </div>
            )}

            {/* Content */}
            {loading ? (
              <div role="status" className="flex justify-center items-center h-40">
                <div className="flex flex-col items-center gap-4">
                  <div className="relative w-12 h-12">
                    <Loader2 className="h-12 w-12 animate-spin text-primary/60" />
                  </div>
                  <p className="text-muted-foreground font-medium">{t('invoices.loading')}</p>
                </div>
              </div>
            ) : isError ? (
              <div role="alert" className="py-16 text-center space-y-4">
                <p>{t('invoices.load_error')}</p>
                <ProfessionalButton variant="outline" onClick={() => refetch()}>{t('invoices.retry')}</ProfessionalButton>
              </div>
            ) : filteredInvoices.length > 0 ? (
              viewMode === 'cards' ? (
                <div aria-busy={isPlaceholderData} className={cn("grid grid-cols-[repeat(auto-fill,minmax(min(100%,19rem),1fr))] gap-4 transition-opacity", isPlaceholderData && "opacity-60")}>
                  {filteredInvoices.map((invoice) => (
                    <InvoiceCard
                      key={invoice.id}
                      invoice={invoice}
                      timezone={timezone}
                      onClone={handleCloneInvoice}
                      onDelete={handleDeleteInvoice}
                      onShare={setShareInvoiceId}
                      review={renderReview(invoice)}
                      canPerformActions={canPerformAction}
                      selected={selectedIds.includes(invoice.id)}
                      onSelectionChange={(selected) => {
                        if (selected) {
                          setSelectedIds(prev => Array.from(new Set([...prev, invoice.id])));
                        } else {
                          setSelectedIds(prev => prev.filter(x => x !== invoice.id));
                        }
                      }}
                    />
                  ))}
                </div>
              ) : (
                <div aria-busy={isPlaceholderData} className={cn("isolate overflow-hidden rounded-xl border border-border/50 bg-card shadow-sm transition-opacity [&_td]:px-2.5 [&_th]:whitespace-nowrap [&_th]:px-2.5", isPlaceholderData && "opacity-60")}>
                  <Table>
                    <TableHeader>
                      <TableRow className="border-b border-border/50">
                        {canPerformAction && <TableHead className="w-10">
                          <Checkbox
                            checked={selectedVisibleCount === 0 ? false : selectedVisibleCount === filteredInvoices.length ? true : "indeterminate"}
                            onCheckedChange={(v) => {
                              if (v) setSelectedIds(prev => Array.from(new Set([...prev, ...filteredInvoices.map(x => x.id)])));
                              else setSelectedIds(prev => prev.filter(id => !filteredInvoices.some(invoice => invoice.id === id)));
                            }}
                            aria-label={t('invoices.select_all')}
                          />
                        </TableHead>}
                        {isVisible('id') && <TableHead className="font-bold text-foreground">{t('common.id')}</TableHead>}
                        <TableHead className="font-bold text-foreground" {...sortProps('number')}>{t('invoices.table.invoice')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('invoices.table.client')}</TableHead>
                        <TableHead className="font-bold text-foreground">{t('invoices.table.status')}</TableHead>
                        {isVisible('due_date') && <TableHead className="font-bold text-foreground" {...sortProps('due_date')}>{t('invoices.table.due_date')}</TableHead>}
                        {isVisible('total') && <TableHead className="text-right font-bold text-foreground" {...sortProps('amount')}>{t('invoices.table.total')}</TableHead>}
                        {isVisible('total_paid') && <TableHead className="text-right font-bold text-foreground">{t('invoices.table.total_paid')}</TableHead>}
                        {isVisible('outstanding_balance') && <TableHead className="text-right font-bold text-foreground" {...sortProps('outstanding')}>{t('invoices.table.outstanding')}</TableHead>}
                        {isVisible('invoice_date') && <TableHead className="font-bold text-foreground" {...sortProps('created_at')}>{t('invoices.table.invoice_date')}</TableHead>}
                        {isVisible('labels') && <TableHead className="font-bold text-foreground">{t('common.labels')}</TableHead>}
                        {isVisible('review') && <TableHead className="font-bold text-foreground">{t('invoices.review.title')}</TableHead>}
                        {isVisible('statement') && <TableHead className="font-bold text-foreground">{t('invoices.table.statement')}</TableHead>}
                        {isVisible('created_by') && <TableHead className="font-bold text-foreground">{t('invoices.table.created_by')}</TableHead>}
                        {canPerformAction && <TableHead className="z-30 w-16 bg-muted text-center font-bold text-foreground sm:sticky sm:right-0">
                          <span className="sr-only">{t('invoices.table.actions')}</span>
                        </TableHead>}
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {filteredInvoices.map((invoice) => {
                        const outstanding = invoice.amount - (invoice.paid_amount || 0);
                        const isSelected = selectedIds.includes(invoice.id);
                        return (
                        <TableRow key={invoice.id} data-state={isSelected ? 'selected' : undefined} className="group data-[state=selected]:!bg-primary/10">
                          {canPerformAction && <TableCell>
                            <Checkbox
                              checked={isSelected}
                              onCheckedChange={(v) => {
                                if (v) setSelectedIds(prev => Array.from(new Set([...prev, invoice.id])));
                                else setSelectedIds(prev => prev.filter(x => x !== invoice.id));
                              }}
                              aria-label={t('invoices.select_named', { number: invoice.number })}
                            />
                          </TableCell>}
                          {isVisible('id') && <TableCell className="font-mono text-xs text-muted-foreground">{invoice.id}</TableCell>}
                          <TableCell className="whitespace-nowrap font-semibold">
                            <Link
                              to={`/invoices/view/${invoice.id}`}
                              className="inline-flex min-h-8 items-center rounded-sm text-foreground underline-offset-4 hover:text-primary hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                            >
                              {invoice.number}
                            </Link>
                          </TableCell>
                          <TableCell className="min-w-[120px] max-w-[220px] break-words font-medium text-foreground">{invoice.client_name}</TableCell>
                          <TableCell>
                            <Badge variant="outline" className={cn('whitespace-nowrap', getStatusConfig(invoice.status).className)}>
                              {t(`invoices.status.${invoice.status}`)}
                            </Badge>
                          </TableCell>
                          {isVisible('due_date') && <TableCell className="whitespace-nowrap text-muted-foreground">{showDate(invoice.due_date)}</TableCell>}
                          {isVisible('total') && <TableCell className="whitespace-nowrap text-right font-semibold tabular-nums text-foreground">
                            <CurrencyDisplay amount={invoice.amount} currency={invoice.currency} />
                          </TableCell>}
                          {isVisible('total_paid') && <TableCell className="whitespace-nowrap text-right tabular-nums text-foreground">
                            <CurrencyDisplay amount={invoice.paid_amount || 0} currency={invoice.currency} />
                          </TableCell>}
                          {isVisible('outstanding_balance') && <TableCell className="whitespace-nowrap text-right tabular-nums">
                            {invoice.status === 'cancelled' ? (
                              <span className="text-muted-foreground">—</span>
                            ) : (
                              <span className={outstanding > 0 ? 'text-warning font-semibold' : 'text-success font-semibold'}>
                                <CurrencyDisplay amount={outstanding} currency={invoice.currency} />
                              </span>
                            )}
                          </TableCell>}
                          {isVisible('invoice_date') && <TableCell className="whitespace-nowrap text-muted-foreground">{showDate(invoice.created_at)}</TableCell>}
                          {isVisible('labels') && <TableCell>
                            <div className="flex flex-wrap gap-1 items-center min-w-[112px] max-w-[220px]">
                              {invoice.labels && invoice.labels.map((label: string, idx: number) => (
                                <Badge
                                  key={idx}
                                  variant="outline"
                                  className="text-xs py-0 pl-2 pr-0.5 h-6 font-medium bg-primary/10 text-primary border-primary/20 flex items-center gap-1 group/badge"
                                >
                                  {label}
                                  {canPerformAction && <button
                                    aria-label={t('invoices.remove_label_named', { label })}
                                    className="inline-flex min-h-6 min-w-6 items-center justify-center hover:text-destructive transition-colors"
                                    onClick={() => {
                                      const next = invoice.labels?.filter((_, i) => i !== idx) || [];
                                      invoiceApi.updateInvoice(invoice.id, { labels: next }).then(() => {
                                        invalidateInvoices();
                                      }).catch((err: any) => {
                                        toast.error(err?.message || t('invoices.labelRemoveFailed'));
                                      });
                                    }}
                                  >
                                    <X className="h-2.5 w-2.5" />
                                  </button>}
                                </Badge>
                              ))}
                              {canPerformAction && <Input
                                placeholder={t('expenses.labels.label_placeholder')}
                                aria-label={t('invoices.add_label_named', { number: invoice.number })}
                                className="w-[108px] h-8 text-xs md:text-xs px-2 bg-muted/20 border-border/40 focus:bg-background transition-all"
                                value={newLabelValueById[invoice.id] || ''}
                                onChange={(ev) => setNewLabelValueById((prev) => ({ ...prev, [invoice.id]: ev.target.value }))}
                                onKeyDown={(ev) => {
                                  if (ev.key === 'Enter' && newLabelValueById[invoice.id]?.trim()) {
                                    const raw = newLabelValueById[invoice.id].trim();
                                    const existing = invoice.labels || [];
                                    if (existing.includes(raw)) { 
                                      setNewLabelValueById((prev) => ({ ...prev, [invoice.id]: '' })); 
                                      return; 
                                    }
                                    const next = [...existing, raw].slice(0, 10);
                                    invoiceApi.updateInvoice(invoice.id, { labels: next }).then(() => {
                                      invalidateInvoices();
                                      setNewLabelValueById((prev) => ({ ...prev, [invoice.id]: '' }));
                                    }).catch((err: any) => {
                                      toast.error(err?.message || t('invoices.labelAddFailed'));
                                    });
                                  }
                                }}
                              />}
                            </div>
                          </TableCell>}
                          {isVisible('review') && <TableCell>{renderReview(invoice)}</TableCell>}
                          {isVisible('statement') && <TableCell>
                            {typeof invoice.statement_id === 'number' && typeof invoice.statement_transaction_id === 'number' ? (
                              <Link to={`/statements?id=${invoice.statement_id}&txn=${invoice.statement_transaction_id}`} className="text-primary hover:underline">#{invoice.statement_transaction_id}</Link>
                            ) : (
                              <span className="text-muted-foreground">{t('expenses.none')}</span>
                            )}
                          </TableCell>}
                          {isVisible('created_by') && <TableCell className="text-muted-foreground">
                            {invoice.created_by_username || invoice.created_by_email || t('common.unknown')}
                          </TableCell>}
                          {canPerformAction && <TableCell className="z-20 bg-card text-center before:pointer-events-none before:absolute before:inset-0 before:transition-colors before:content-[''] group-even:before:bg-muted/[0.18] group-hover:before:bg-muted/55 group-data-[state=selected]:before:!bg-primary/10 relative sm:sticky sm:right-0 sm:border-l sm:border-border/60">
                              <DropdownMenu>
                                <DropdownMenuTrigger asChild>
                                  <Button variant="ghost" size="icon" aria-label={t("invoices.actions_for", { number: invoice.number })}>
                                    <MoreHorizontal className="h-4 w-4" />
                                  </Button>
                                </DropdownMenuTrigger>
                                <DropdownMenuContent align="end">
                                  <DropdownMenuItem asChild>
                                    <Link to={`/invoices/view/${invoice.id}`} className="flex items-center">
                                      <Eye className="mr-2 h-4 w-4" /> {t('common.view')}
                                    </Link>
                                  </DropdownMenuItem>
                                  <DropdownMenuItem asChild>
                                    <Link to={`/invoices/edit/${invoice.id}`} className="flex items-center">
                                      <Pencil className="mr-2 h-4 w-4" /> {t('common.edit')}
                                    </Link>
                                  </DropdownMenuItem>
                                  <DropdownMenuItem onClick={() => handleCloneInvoice(invoice.id)}>
                                    <Copy className="mr-2 h-4 w-4" /> {t('invoices.clone')}
                                  </DropdownMenuItem>
                                  <DropdownMenuItem onClick={() => setShareInvoiceId(invoice.id)}>
                                    <Share2 className="mr-2 h-4 w-4" /> {t('invoices.share')}
                                  </DropdownMenuItem>
                                  <DropdownMenuSeparator />
                                  <DropdownMenuItem className="text-destructive focus:text-destructive" onClick={() => handleDeleteInvoice(invoice.id)}>
                                    <Trash2 className="mr-2 h-4 w-4" /> {t('common.delete')}
                                  </DropdownMenuItem>
                                </DropdownMenuContent>
                              </DropdownMenu>
                          </TableCell>}
                        </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </div>
              )
            ) : (
              <div className="text-center py-20 bg-gradient-to-br from-muted/30 to-muted/10 rounded-2xl border-2 border-dashed border-muted-foreground/20">
                <div className="bg-gradient-to-br from-primary/20 to-primary/10 w-20 h-20 rounded-full flex items-center justify-center mx-auto mb-6">
                  <FileText className="h-10 w-10 text-primary/60" />
                </div>
                <h3 className="text-2xl font-bold text-foreground mb-2">{t(searchQuery || labelFilter || statusFilter !== 'all' ? 'invoices.no_matches' : 'invoices.no_invoices')}</h3>
                <p className="text-muted-foreground max-w-sm mx-auto mb-8">
                  {t(searchQuery || labelFilter || statusFilter !== 'all' ? 'invoices.no_matches_description' : 'invoices.no_invoices_description')}
                </p>
                {(searchQuery || labelFilter || statusFilter !== 'all') ? (
                  <ProfessionalButton variant="outline" onClick={() => { setSearchQuery(''); setLabelFilter(''); setStatusFilter('all'); setPage(1); }}>{t('invoices.clear_filters')}</ProfessionalButton>
                ) : canPerformAction && (
                  <ProfessionalButton asChild variant="gradient" size="lg" className="shadow-lg">
                    <Link to="/invoices/new">
                      <Plus className="h-4 w-4" />
                      {t('invoices.create_your_first_invoice')}
                    </Link>
                  </ProfessionalButton>
                )}
              </div>
            )}
            {/* Pagination */}
            <div className="flex flex-col sm:flex-row items-center justify-between gap-4 mt-6 pt-6 border-t border-border/50">
              <div role="status" className="text-sm text-muted-foreground">
                {t('common.showing_results', { shown: invoices.length, total: totalInvoices })}
              </div>
              <nav aria-label={t('invoices.pagination')} className="flex items-center gap-2">
                <ProfessionalButton
                  variant="outline"
                  size="sm"
                  onClick={() => setPage(prev => Math.max(1, prev - 1))}
                  disabled={page === 1}
                  className="h-9 px-4"
                >
                  {t('common.previous')}
                </ProfessionalButton>
                <div className="flex items-center gap-1">
                  {Array.from({ length: totalPages }, (_, i) => i + 1)
                    .filter(p => p === 1 || p === totalPages || Math.abs(p - page) <= 1)
                    .map((p, i, arr) => (
                      <div key={p} className="flex items-center">
                        {i > 0 && arr[i - 1] !== p - 1 && <span className="text-muted-foreground px-1">...</span>}
                        <ProfessionalButton
                          variant={page === p ? "default" : "outline"}
                          size="sm"
                          onClick={() => setPage(p)}
                          aria-label={t('invoices.go_to_page', { page: p })}
                          aria-current={page === p ? 'page' : undefined}
                          className={`h-9 w-9 p-0 ${page === p ? 'shadow-md shadow-primary/20' : ''}`}
                        >
                          {p}
                        </ProfessionalButton>
                      </div>
                    ))}
                </div>
                <ProfessionalButton
                  variant="outline"
                  size="sm"
                  onClick={() => setPage(prev => Math.min(totalPages, prev + 1))}
                  disabled={page >= totalPages}
                  className="h-9 px-4"
                >
                  {t('common.next')}
                </ProfessionalButton>
              </nav>
            </div>
          </ContentSection>
        </ProfessionalCard >
      </div >

      {/* Review Diff Modal */}
      {selectedReviewInvoice && (
        <ReviewDiffModal
          isOpen={reviewModalOpen}
          onClose={() => setReviewModalOpen(false)}
          originalData={{
            amount: selectedReviewInvoice.amount,
            date: selectedReviewInvoice.date,
            vendor: selectedReviewInvoice.client_name, // Using client name as vendor proxy
            category: '', // Invoice doesn't have simple category field
            notes: selectedReviewInvoice.notes,
            tax_amount: 0 // Not in basic invoice list
          }}
          reviewResult={selectedReviewInvoice.review_result || {}}
          onAccept={handleAcceptReview}
          onReject={handleRejectReview}
          onRetrigger={handleRetriggerReview}
          isAccepting={isAcceptingReview}
          isRejecting={isRejectingReview}
          isRetriggering={isRetriggeringReview}
          type="invoice"
          readOnly={!canPerformAction || selectedReviewInvoice?.review_status === 'reviewed' || selectedReviewInvoice?.review_status === 'no_diff'}
        />
      )}

      {/* Permanent Delete Modal */}
      < AlertDialog open={permanentDeleteModalOpen} onOpenChange={setPermanentDeleteModalOpen} >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('invoices.permanent_delete_confirm_title')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('invoices.permanent_delete_confirm_description')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction onClick={confirmPermanentDelete} className="bg-destructive text-destructive-foreground hover:bg-destructive/90">
              <Trash2 className="mr-2 h-4 w-4" />
              {t('invoices.permanent_delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog >

      {/* Delete Invoice Modal */}
      < AlertDialog open={deleteModalOpen} onOpenChange={setDeleteModalOpen} >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('invoices.delete_confirm_title')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('invoices.delete_confirm_description')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction onClick={confirmDeleteInvoice} className="bg-destructive text-destructive-foreground hover:bg-destructive/90">
              {t('invoices.delete')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog >

      {/* Bulk Delete Modal */}
      < AlertDialog open={bulkDeleteModalOpen} onOpenChange={setBulkDeleteModalOpen} >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {selectedIds.length === 1
                ? t('invoices.delete_single_title')
                : t('invoices.delete_multiple_title', { count: selectedIds.length })
              }
            </AlertDialogTitle>
            <AlertDialogDescription>
              {selectedIds.length === 1
                ? t('invoices.delete_single_description')
                : t('invoices.delete_multiple_description', { count: selectedIds.length })
              }
              {selectedHiddenCount > 0 && (
                <span className="mt-2 block font-medium text-warning">{t('invoices.selected_not_shown', { count: selectedHiddenCount })}</span>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction
              onClick={confirmBulkDelete}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
            >
              <Trash2 className="mr-2 h-4 w-4" />
              {selectedIds.length === 1
                ? t('invoices.move_to_recycle_bin')
                : t('invoices.move_multiple_to_recycle_bin')
              }
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog >

      {/* Empty Recycle Bin Modal */}
      < AlertDialog open={emptyRecycleBinModalOpen} onOpenChange={setEmptyRecycleBinModalOpen} >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t('recycleBin.empty_recycle_bin_confirm_title')}</AlertDialogTitle>
            <AlertDialogDescription>
              {t('recycleBin.empty_recycle_bin_confirm_description')}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>{t('common.cancel')}</AlertDialogCancel>
            <AlertDialogAction onClick={confirmEmptyRecycleBin} className="bg-destructive text-destructive-foreground hover:bg-destructive/90">
              <Trash2 className="mr-2 h-4 w-4" />
              {t('recycleBin.empty_recycle_bin')}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog >
      {shareInvoiceId !== null && (
        <ShareButton recordType="invoice" recordId={shareInvoiceId} open onOpenChange={(open) => { if (!open) setShareInvoiceId(null); }} />
      )}
    </>
  );
};

export default Invoices;
