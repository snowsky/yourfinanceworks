import { useState, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { 
  Select, 
  SelectContent, 
  SelectItem, 
  SelectTrigger, 
  SelectValue 
} from '@/components/ui/select';
import { 
  Table, 
  TableBody, 
  TableCell, 
  TableHead, 
  TableHeader, 
  TableRow 
} from '@/components/ui/table';
import { 
  DropdownMenu, 
  DropdownMenuContent, 
  DropdownMenuItem, 
  DropdownMenuTrigger 
} from '@/components/ui/dropdown-menu';
import { 
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { 
  Download, 
  RefreshCw, 
  Search, 
  MoreHorizontal,
  Trash2,
  Calendar,
  FileText,
  AlertCircle,
  CheckCircle,
  Clock,
  XCircle
} from 'lucide-react';
import { reportApi, downloadReportWhenReady, ReportHistory as ReportHistoryType } from '@/lib/api';
import { toast } from 'sonner';
import { format } from 'date-fns';

interface ReportHistoryProps {
  className?: string;
}

interface ReportHistoryFilters {
  search: string;
  reportType: string;
  status: string;
  dateFrom: string;
  dateTo: string;
}

const REPORT_TYPE_LABELS = {
  client: 'Client Reports',
  invoice: 'Invoice Reports', 
  payment: 'Payment Reports',
  expense: 'Expense Reports',
  statement: 'Statement Reports',
  inventory: 'Inventory Reports',
  cash_flow: 'Cash Flow Reports'
};

const STATUS_LABELS = {
  pending: 'Pending',
  generating: 'Generating',
  completed: 'Completed',
  failed: 'Failed'
};

const STATUS_COLORS = {
  pending: 'bg-warning/10 text-warning',
  generating: 'bg-primary/10 text-primary',
  completed: 'bg-success/10 text-success',
  failed: 'bg-destructive/10 text-destructive'
};

const STATUS_ICONS = {
  pending: Clock,
  generating: RefreshCw,
  completed: CheckCircle,
  failed: XCircle
};

export function ReportHistory({ className }: ReportHistoryProps) {
  const { t } = useTranslation();
  const [reports, setReports] = useState<ReportHistoryType[]>([]);
  const [loading, setLoading] = useState(true);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [limit] = useState(20);
  const [downloadingReports, setDownloadingReports] = useState<Set<number>>(new Set());
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false);
  const [reportToDelete, setReportToDelete] = useState<ReportHistoryType | null>(null);
  
  const [filters, setFilters] = useState<ReportHistoryFilters>({
    search: '',
    reportType: '',
    status: '',
    dateFrom: '',
    dateTo: ''
  });

  const loadReports = async () => {
    try {
      setLoading(true);
      const reportType = filters.reportType && filters.reportType !== 'all' ? filters.reportType : undefined;
      const status = filters.status && filters.status !== 'all' ? filters.status : undefined;
      const response = await reportApi.getHistory(limit, page * limit, reportType, status);
      setReports(response.reports);
      setTotal(response.total);
    } catch (error) {
      console.error('Failed to load report history:', error);
      toast.error('Failed to load report history');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadReports();
  }, [page, filters.reportType, filters.status]);

  const handleDownload = async (report: ReportHistoryType) => {
    if (report.status !== 'completed') {
      toast.error('Report is not ready for download');
      return;
    }

    try {
      setDownloadingReports(prev => new Set(prev).add(report.id));
      await downloadReportWhenReady(report.id, report.parameters?.export_format);
      toast.success('Report downloaded');
    } catch (error: any) {
      console.error('Download failed:', error);
      toast.error(error?.status === 404
        ? 'This report file is no longer available. Generate it again.'
        : error?.message || 'Failed to download report');
    } finally {
      setDownloadingReports(prev => {
        const newSet = new Set(prev);
        newSet.delete(report.id);
        return newSet;
      });
    }
  };

  const handleDelete = async () => {
    if (!reportToDelete) return;
    
    try {
      await reportApi.deleteReport(reportToDelete.id);
      toast.success('Report deleted');
      if (reports.length === 1 && page > 0) {
        setPage(prev => prev - 1); // the page is now empty: the effect reloads the previous one
      } else {
        loadReports();
      }
    } catch (error) {
      console.error('Delete failed:', error);
      toast.error('Failed to delete report');
    } finally {
      setDeleteDialogOpen(false);
      setReportToDelete(null);
    }
  };

  const getStatusIcon = (status: string) => {
    const Icon = STATUS_ICONS[status as keyof typeof STATUS_ICONS] || AlertCircle;
    return <Icon className="h-4 w-4" />;
  };

  const filteredReports = reports.filter(report => {
    if (filters.search) {
      const searchLower = filters.search.toLowerCase();
      return (
        report.report_type.toLowerCase().includes(searchLower) ||
        (report.parameters.filters?.client_name || '').toLowerCase().includes(searchLower)
      );
    }
    return true;
  });

  const totalPages = Math.ceil(total / limit);

  return (
    <div className={className}>
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <FileText className="h-5 w-5" />
              Report History
            </CardTitle>
            <Button onClick={loadReports} variant="outline" size="sm">
              <RefreshCw className="h-4 w-4 mr-2" />
              Refresh
            </Button>
          </div>
        </CardHeader>
        <CardContent>
          {/* Filters */}
          <div className="flex flex-wrap gap-4 mb-6">
            <div className="flex-1 min-w-[200px]">
              <div className="relative">
                <Search className="absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground h-4 w-4" />
                <Input
                  placeholder={t('reports.search_placeholder')}
                  value={filters.search}
                  onChange={(e) => setFilters(prev => ({ ...prev, search: e.target.value }))}
                  className="pl-10"
                />
              </div>
            </div>
            
            <Select
              value={filters.reportType || undefined}
              onValueChange={(value) => { setPage(0); setFilters(prev => ({ ...prev, reportType: value || '' })); }}
            >
              <SelectTrigger className="w-[180px]" aria-label="Report Type">
                <SelectValue placeholder="Report Type" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All Types</SelectItem>
                {Object.entries(REPORT_TYPE_LABELS).map(([value, label]) => (
                  <SelectItem key={value} value={value}>{label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            
            <Select
              value={filters.status || undefined}
              onValueChange={(value) => { setPage(0); setFilters(prev => ({ ...prev, status: value || '' })); }}
            >
              <SelectTrigger className="w-[150px]" aria-label="Status">
                <SelectValue placeholder="Status" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All Status</SelectItem>
                {Object.entries(STATUS_LABELS).map(([value, label]) => (
                  <SelectItem key={value} value={value}>{label}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* Reports Table */}
          {loading ? (
            <div className="flex items-center justify-center py-8">
              <RefreshCw className="h-6 w-6 animate-spin mr-2" />
              Loading reports...
            </div>
          ) : filteredReports.length === 0 ? (
            <div className="text-center py-8 text-muted-foreground">
              <FileText className="h-12 w-12 mx-auto mb-4 text-muted-foreground" />
              <p>No reports found</p>
              <p className="text-sm">Generate your first report to see it here</p>
            </div>
          ) : (
            <div className="space-y-4">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Report Type</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Generated</TableHead>
                    <TableHead>Expires</TableHead>
                    <TableHead>Format</TableHead>
                    <TableHead className="text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredReports.map((report) => (
                    <TableRow key={report.id}>
                      <TableCell>
                        <div>
                          <div className="font-medium">
                            {REPORT_TYPE_LABELS[report.report_type as keyof typeof REPORT_TYPE_LABELS]}
                          </div>
                          {report.parameters.filters?.client_name && (
                            <div className="text-sm text-muted-foreground">
                              Client: {report.parameters.filters.client_name}
                            </div>
                          )}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge className={STATUS_COLORS[report.status as keyof typeof STATUS_COLORS]}>
                          <div className="flex items-center gap-1">
                            {getStatusIcon(report.status)}
                            {STATUS_LABELS[report.status as keyof typeof STATUS_LABELS]}
                          </div>
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <div className="flex items-center gap-1">
                          <Calendar className="h-4 w-4 text-muted-foreground" />
                          {format(new Date(report.generated_at), 'MMM dd, yyyy HH:mm')}
                        </div>
                      </TableCell>
                      <TableCell>
                        {report.expires_at ? (
                          <div className="text-sm text-muted-foreground">
                            {format(new Date(report.expires_at), 'MMM dd, yyyy')}
                          </div>
                        ) : (
                          <span className="text-muted-foreground">-</span>
                        )}
                      </TableCell>
                      <TableCell>
                        <Badge variant="outline">
                          {(report.parameters.export_format || 'pdf').toUpperCase()}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right">
                        <div className="flex items-center justify-end gap-2">
                          {report.status === 'completed' && (
                            <Button
                              size="sm"
                              variant="outline"
                              aria-label="Download report"
                              onClick={() => handleDownload(report)}
                              disabled={downloadingReports.has(report.id)}
                            >
                              {downloadingReports.has(report.id) ? (
                                <RefreshCw className="h-4 w-4 animate-spin" />
                              ) : (
                                <Download className="h-4 w-4" />
                              )}
                            </Button>
                          )}
                          
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <Button variant="ghost" size="sm" aria-label="More actions">
                                <MoreHorizontal className="h-4 w-4" />
                              </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end">
                              <DropdownMenuItem
                                onClick={() => {
                                  setReportToDelete(report);
                                  setDeleteDialogOpen(true);
                                }}
                                className="text-destructive"
                              >
                                <Trash2 className="h-4 w-4 mr-2" />
                                Delete
                              </DropdownMenuItem>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>

              {/* Pagination */}
              {totalPages > 1 && (
                <div className="flex items-center justify-between">
                  <div className="text-sm text-muted-foreground">
                    Showing {page * limit + 1} to {Math.min((page + 1) * limit, total)} of {total} reports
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
                      onClick={() => setPage(prev => Math.min(totalPages - 1, prev + 1))}
                      disabled={page >= totalPages - 1}
                    >
                      Next
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Delete Confirmation Dialog */}
      <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Report</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete this report? This action cannot be undone.
              {reportToDelete && (
                <div className="mt-2 p-2 bg-muted rounded text-sm">
                  <strong>{REPORT_TYPE_LABELS[reportToDelete.report_type as keyof typeof REPORT_TYPE_LABELS]}</strong>
                  <br />
                  Generated: {format(new Date(reportToDelete.generated_at), 'MMM dd, yyyy HH:mm')}
                </div>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={handleDelete} className="bg-destructive hover:bg-destructive/90">
              Delete Report
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

    </div>
  );
}