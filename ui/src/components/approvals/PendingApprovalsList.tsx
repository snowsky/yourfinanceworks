import React, { useState, useEffect, useRef } from 'react';
import { parseDateOnly } from '@/lib/utils';
import { useNavigate } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { approvalApi } from '@/lib/api';
import { ExpenseApproval } from '@/types';
import { MarkdownView } from '@/components/markdown/MarkdownView';
import {
  Search,
  Filter,
  Calendar,
  DollarSign,
  Building,
  SortAsc,
  SortDesc,
  Eye,
  Receipt
} from 'lucide-react';
import { toast } from 'sonner';
import { formatDistanceToNow } from 'date-fns';
import { useTranslation } from 'react-i18next';

interface PendingApprovalsListProps {
  onApprovalAction?: () => void;
}

interface Filters {
  category?: string;
  min_amount?: number;
  max_amount?: number;
  sort_by: string;
  sort_order: 'asc' | 'desc';
}

export function PendingApprovalsList({ onApprovalAction }: PendingApprovalsListProps) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [approvals, setApprovals] = useState<ExpenseApproval[]>([]);
  const [loading, setLoading] = useState(true);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [searchQuery, setSearchQuery] = useState('');
  const [filters, setFilters] = useState<Filters>({
    sort_by: 'submitted_at',
    sort_order: 'desc'
  });
  const [showFilters, setShowFilters] = useState(false);
  const [error, setError] = useState(false);

  const pageSize = 10;
  const requestId = useRef(0);
  const hasLoaded = useRef(false);

  useEffect(() => {
    fetchApprovals();
  }, [page, filters, searchQuery]);

  const fetchApprovals = async () => {
    const currentRequest = ++requestId.current;
    try {
      setLoading(true);
      setError(false);
      const data = await approvalApi.getPendingApprovals({
        limit: pageSize,
        offset: page * pageSize,
        search: searchQuery,
        ...filters
      });
      if (currentRequest !== requestId.current) return;
      hasLoaded.current = true;
      setApprovals(data.approvals || []);
      setTotal(data.total || 0);
    } catch (error: any) {
      if (currentRequest !== requestId.current) return;
      console.error('Failed to fetch pending approvals:', error);
      hasLoaded.current = true;
      setError(true);
    } finally {
      if (currentRequest === requestId.current) setLoading(false);
    }
  };

  const handleApprovalAction = async (approvalId: number, action: 'approve' | 'reject', data?: any) => {
    try {
      if (action === 'approve') {
        await approvalApi.approveExpense(approvalId, data?.notes);
        toast.success('Expense approved successfully');
      } else {
        await approvalApi.rejectExpense(approvalId, data?.reason, data?.notes);
        toast.success('Expense rejected successfully');
      }

      // Refresh the list
      await fetchApprovals();
      onApprovalAction?.();
    } catch (error) {
      console.error(`Failed to ${action} expense:`, error);
      toast.error(`Failed to ${action} expense`);
    }
  };

  const handleSortChange = (sortBy: string) => {
    setPage(0);
    setFilters(prev => ({
      ...prev,
      sort_by: sortBy,
      sort_order: prev.sort_by === sortBy && prev.sort_order === 'asc' ? 'desc' : 'asc'
    }));
  };

  const filteredApprovals = approvals;

  if (loading && !hasLoaded.current) {
    return (
      <div className="space-y-4">
        {[...Array(3)].map((_, i) => (
          <Card key={i}>
            <CardContent className="p-4">
              <div className="flex items-center justify-between">
                <div className="space-y-2 flex-1">
                  <Skeleton className="h-4 w-32" />
                  <Skeleton className="h-3 w-48" />
                  <Skeleton className="h-3 w-24" />
                </div>
                <div className="flex gap-2">
                  <Skeleton className="h-8 w-20" />
                  <Skeleton className="h-8 w-20" />
                </div>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Search and Filters */}
      <div className="flex flex-col sm:flex-row gap-4">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground h-4 w-4" />
          <Input
            aria-label={t('approvalDashboard.search_expenses', 'Search expenses')}
            placeholder={t('expenses.search_placeholder')}
            value={searchQuery}
            onChange={(e) => { setPage(0); setSearchQuery(e.target.value); }}
            className="pl-10"
          />
        </div>

        <div className="flex gap-2">
          <Button
            variant="outline"
            size="sm"
            aria-expanded={showFilters}
            onClick={() => setShowFilters(!showFilters)}
            className="flex items-center gap-2"
          >
            <Filter className="h-4 w-4" />
            {t('approvalDashboard.filters', 'Filters')}
          </Button>

          <Select value={filters.sort_by} onValueChange={handleSortChange}>
            <SelectTrigger className="w-40" aria-label={t('approvalDashboard.sort_by', 'Sort by')}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="submitted_at">{t('approvalDashboard.date_submitted', 'Date Submitted')}</SelectItem>
              <SelectItem value="amount">{t('approvalDashboard.amount', 'Amount')}</SelectItem>
              <SelectItem value="category">{t('approvalDashboard.category', 'Category')}</SelectItem>
              <SelectItem value="vendor">{t('approvalDashboard.vendor', 'Vendor')}</SelectItem>
            </SelectContent>
          </Select>

          <Button
            variant="outline"
            size="sm"
            aria-label={t('approvalDashboard.sort_direction', { defaultValue: 'Sort {{direction}}', direction: filters.sort_order === 'asc' ? 'ascending' : 'descending' })}
            onClick={() => handleSortChange(filters.sort_by)}
            className="px-2"
          >
            {filters.sort_order === 'asc' ? <SortAsc className="h-4 w-4" /> : <SortDesc className="h-4 w-4" />}
          </Button>
        </div>
      </div>

      {/* Advanced Filters */}
      {showFilters && (
        <Card>
          <CardContent className="p-4">
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <div>
                <label htmlFor="approval-category" className="text-sm font-medium mb-2 block">{t('approvalDashboard.category', 'Category')}</label>
                <Input id="approval-category"
                  placeholder="Filter by category"
                  value={filters.category || ''}
                  onChange={(e) => { setPage(0); setFilters(prev => ({ ...prev, category: e.target.value || undefined })); }}
                />
              </div>
              <div>
                <label htmlFor="approval-min" className="text-sm font-medium mb-2 block">{t('approvalDashboard.min_amount', 'Min Amount')}</label>
                <Input id="approval-min"
                  type="number"
                  placeholder="0.00"
                  value={filters.min_amount || ''}
                  onChange={(e) => { setPage(0); setFilters(prev => ({ ...prev, min_amount: e.target.value ? parseFloat(e.target.value) : undefined })); }}
                />
              </div>
              <div>
                <label htmlFor="approval-max" className="text-sm font-medium mb-2 block">{t('approvalDashboard.max_amount', 'Max Amount')}</label>
                <Input id="approval-max"
                  type="number"
                  placeholder="1000.00"
                  value={filters.max_amount || ''}
                  onChange={(e) => { setPage(0); setFilters(prev => ({ ...prev, max_amount: e.target.value ? parseFloat(e.target.value) : undefined })); }}
                />
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* Approvals List */}
      {loading ? (
        <div role="status" className="py-6 text-muted-foreground">{t('approvalDashboard.loading_expenses', 'Loading pending expenses…')}</div>
      ) : error ? (
        <div role="alert" className="rounded-lg border p-4 space-y-3">
          <p>{t('approvalDashboard.expenses_load_error', 'Could not load pending expenses.')}</p>
          <Button variant="outline" onClick={fetchApprovals}>{t('approvalDashboard.retry', 'Retry')}</Button>
        </div>
      ) : filteredApprovals.length === 0 ? (
        <Card className="border-dashed">
          <CardContent className="flex flex-col items-center justify-center py-12 text-center">
            <div className="bg-primary/5 p-6 rounded-full mb-6 ring-8 ring-primary/2">
              <Receipt className="h-12 w-12 text-primary/40" />
            </div>
            <h3 className="text-xl font-semibold mb-2">
              {searchQuery || Object.values(filters).some(v => v && v !== 'submitted_at' && v !== 'desc')
                ? t('approvalDashboard.no_approvals_match_your_search_criteria')
                : t('approvalDashboard.no_pending_approvals_title')}
            </h3>
            <p className="text-muted-foreground max-w-sm mx-auto">
              {searchQuery || Object.values(filters).some(v => v && v !== 'submitted_at' && v !== 'desc')
                ? t('approvalDashboard.try_adjusting_filters')
                : t('approvalDashboard.no_pending_approvals_description', "You're all caught up! There are no items waiting for your review at the moment.")}
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-3">
          {filteredApprovals.map((approval) => (
            <Card key={approval.id} className="hover:shadow-md transition-shadow">
              <CardContent className="p-4">
                <div className="flex items-center justify-between">
                  <div className="flex-1 space-y-2">
                    <div className="flex items-center gap-2 flex-wrap">
                      <Badge variant="outline" className="flex items-center gap-1">
                        <DollarSign className="h-3 w-3" />
                        {approval.expense?.currency || 'USD'} {approval.expense?.amount?.toFixed(2)}
                      </Badge>

                      <Badge variant="secondary">
                        {approval.expense?.category}
                      </Badge>

                      {approval.expense?.vendor && (
                        <Badge variant="outline" className="flex items-center gap-1">
                          <Building className="h-3 w-3" />
                          {approval.expense?.vendor}
                        </Badge>
                      )}

                      <Badge variant="outline" className="flex items-center gap-1">
                        <Calendar className="h-3 w-3" />
                        {(approval.expense?.expense_date ? parseDateOnly(approval.expense.expense_date).toLocaleDateString() : '')}
                      </Badge>
                    </div>

                    {approval.expense?.notes && (
                      <MarkdownView
                        source={approval.expense.notes}
                        className="text-muted-foreground"
                      />
                    )}

                    <div className="flex items-center gap-4 text-xs text-muted-foreground">
                      <span>
                        Submitted {approval.submitted_at && !isNaN(new Date(approval.submitted_at).getTime()) ? formatDistanceToNow(new Date(approval.submitted_at)) : 'recently'} ago
                      </span>
                      {approval.on_behalf_of && (
                        <span className="font-medium text-foreground">
                          {t('approvalDelegation.on_behalf_of', { defaultValue: 'For {{name}}', name: approval.on_behalf_of })}
                        </span>
                      )}
                      {approval.approval_rule && (
                        <span>Rule: {approval.approval_rule.name}</span>
                      )}
                    </div>
                  </div>

                  <div className="flex-shrink-0 flex flex-col gap-2">
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => navigate(`/expenses/view/${approval.expense_id}`)}
                      className="w-full"
                    >
                      <Eye className="h-4 w-4 mr-2" />
                      {t('approvalDashboard.view_details', 'View Details')}
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* Pagination */}
      {total > pageSize && (
        <div className="flex items-center justify-between">
          <div className="text-sm text-muted-foreground">
            Showing {page * pageSize + 1} to {Math.min((page + 1) * pageSize, total)} of {total} approvals
          </div>

          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPage(prev => Math.max(0, prev - 1))}
              disabled={page === 0}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setPage(prev => prev + 1)}
              disabled={(page + 1) * pageSize >= total}
            >
              Next
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
