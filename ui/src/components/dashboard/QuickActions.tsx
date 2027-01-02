import React, { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { CurrencyDisplay } from '@/components/ui/currency-display';
import { Separator } from '@/components/ui/separator';
import {
    Plus,
    FileText,
    Users,
    DollarSign,
    Upload,
    Clock,
    AlertCircle,
    Package,
    ListChecks,
    BarChart,
    ArrowRight
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { canPerformActions, getCurrentUser } from '@/utils/auth';
import { approvalApi } from '@/lib/api';
import { toast } from 'sonner';
import { QuickActionsLoading } from './QuickActionsLoading';

type ActionTone = 'inflow' | 'outflow' | 'record' | 'waiting';

// The same money roles as the metric cards above
const TONE_ICON: Record<ActionTone, string> = {
    inflow: 'bg-success/10 text-success',
    outflow: 'bg-outflow/10 text-outflow',
    record: 'bg-info/10 text-info',
    waiting: 'bg-warning/10 text-warning',
};

const TONE_CARD: Record<ActionTone, string> = {
    inflow: 'border-success/35 bg-success/10 hover:bg-success/15',
    outflow: 'border-outflow/35 bg-outflow/10 hover:bg-outflow/15',
    record: 'border-info/35 bg-info/10 hover:bg-info/15',
    waiting: 'border-warning/35 bg-warning/10 hover:bg-warning/15',
};

interface QuickAction {
    id: string;
    title: string;
    description: string;
    icon: React.ComponentType<{ className?: string }>;
    href?: string;
    onClick?: () => void;
    variant?: 'default' | 'primary' | 'warning';
    /** What the action touches: money in, money out, or a record. */
    tone?: ActionTone;
    badge?: string | number;
    disabled?: boolean;
    requiresPermission?: boolean;
}

interface PendingItem {
    id: number;
    type: 'expense' | 'invoice' | 'approval';
    title: string;
    amount?: number;
    currency?: string;
    daysOverdue?: number;
    priority?: 'high' | 'medium' | 'low';
}

export function QuickActions() {
    const { t } = useTranslation();
    const navigate = useNavigate();
    const [pendingApprovals, setPendingApprovals] = useState<number>(0);
    const [pendingItems, setPendingItems] = useState<PendingItem[]>([]);
    const [loading, setLoading] = useState(true);
    const user = getCurrentUser();
    const canPerform = canPerformActions();

    // Fetch pending items and approvals
    useEffect(() => {
        const fetchPendingData = async () => {
            try {
                setLoading(true);

                // Fetch pending approvals count
                if (user?.role === 'admin' || user?.role === 'user') {
                    try {
                        const response = await approvalApi.getPendingApprovals();
                        const approvals = response.approvals || [];
                        setPendingApprovals(approvals.length);

                        // Convert approvals to pending items
                        const approvalItems: PendingItem[] = approvals.slice(0, 3).map(approval => ({
                            id: approval.id,
                            type: 'approval' as const,
                            title: `Expense #${approval.expense_id}`,
                            amount: approval.expense?.amount,
                            currency: approval.expense?.currency,
                            priority: 'high' as const
                        }));

                        setPendingItems(approvalItems);
                    } catch (error) {
                        console.error('Failed to fetch pending approvals:', error);
                    }
                }

                // You can add more pending items here (overdue invoices, etc.)

            } catch (error) {
                console.error('Failed to fetch pending data:', error);
            } finally {
                setLoading(false);
            }
        };

        fetchPendingData();
    }, [user?.role]);

    const primaryActions: QuickAction[] = [
        {
            id: 'new-expense',
            title: t('dashboard.quick_actions.new_expense'),
            description: t('dashboard.quick_actions.new_expense_desc'),
            icon: Plus,
            href: '/expenses/new',
            tone: 'outflow',
            variant: 'primary',
            requiresPermission: true
        },
        {
            id: 'new-invoice',
            title: t('dashboard.quick_actions.new_invoice'),
            description: t('dashboard.quick_actions.new_invoice_desc'),
            icon: FileText,
            href: '/invoices/new',
            tone: 'inflow',
            variant: 'primary',
            requiresPermission: true
        },
        {
            id: 'import-expenses',
            title: t('dashboard.quick_actions.import_expenses'),
            description: t('dashboard.quick_actions.import_expenses_desc'),
            icon: Upload,
            href: '/expenses/import',
            tone: 'outflow',
            variant: 'default',
            requiresPermission: true
        },
        {
            id: 'add-client',
            title: t('dashboard.quick_actions.add_client'),
            description: t('dashboard.quick_actions.add_client_desc'),
            icon: Users,
            href: '/clients/new',
            tone: 'record',
            variant: 'default',
            requiresPermission: true
        }
    ];

    const secondaryActions: QuickAction[] = [
        ...(canPerform ? [{
            id: 'pending-approvals',
            title: t('dashboard.quick_actions.pending_approvals'),
            description: t('dashboard.quick_actions.pending_approvals_desc'),
            icon: ListChecks,
            href: '/approvals',
            badge: pendingApprovals > 0 ? pendingApprovals : undefined,
            variant: pendingApprovals > 0 ? 'warning' as const : 'default' as const
        }] : []),
        {
            id: 'inventory',
            title: t('dashboard.quick_actions.inventory'),
            description: t('dashboard.quick_actions.inventory_desc'),
            icon: Package,
            href: '/inventory',
            variant: 'default'
        },
        {
            id: 'reports',
            title: t('dashboard.quick_actions.reports'),
            description: t('dashboard.quick_actions.reports_desc'),
            icon: BarChart,
            href: '/reports',
            variant: 'default'
        },
        {
            id: 'reminders',
            title: t('dashboard.quick_actions.reminders'),
            description: t('dashboard.quick_actions.reminders_desc'),
            icon: Clock,
            href: '/reminders',
            variant: 'default',
            requiresPermission: true
        }
    ];

    const handleActionClick = (action: QuickAction) => {
        if (action.disabled) return;

        if (action.requiresPermission && !canPerform) {
            toast.error('You do not have permission to perform this action');
            return;
        }

        if (action.onClick) {
            action.onClick();
        } else if (action.href) {
            navigate(action.href);
        }
    };

    if (loading) {
        return <QuickActionsLoading />;
    }

    return (
        <div className="space-y-6">
            {/* Primary Actions */}
            <div className="space-y-4">
                <div className="space-y-2">
                    <h3 className="text-sm font-semibold tracking-wide text-muted-foreground uppercase">
                        {t('dashboard.quick_actions.core_actions')}
                    </h3>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        {primaryActions.map((action) => {
                            const Icon = action.icon;
                            const isDisabled = action.requiresPermission && !canPerform;

                            return (
                                <Button
                                    key={action.id}
                                    onClick={() => handleActionClick(action)}
                                    disabled={isDisabled}
                                    className={cn(
                                        "group h-auto w-full rounded-xl border p-4 flex items-start gap-3 text-left transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md focus:ring-2 focus:ring-offset-2",
                                        "text-foreground",
                                        action.variant === 'primary'
                                            ? TONE_CARD[action.tone ?? 'record']
                                            : 'border-border bg-card hover:bg-muted/40'
                                    )}
                                    aria-label={`${action.title}: ${action.description}`}
                                >
                                    <div className={cn(
                                        "mt-0.5 rounded-lg p-2",
                                        TONE_ICON[action.tone ?? 'record'],
                                        action.variant === 'primary' && 'bg-card'
                                    )}>
                                        <Icon className="h-4 w-4" />
                                    </div>
                                    <div className="min-w-0 flex-1">
                                        <div className="font-semibold text-sm leading-tight">{action.title}</div>
                                        <div className={cn(
                                            "mt-1 text-xs leading-relaxed",
                                            action.variant === 'primary' ? "text-foreground/75" : "text-muted-foreground"
                                        )}>{action.description}</div>
                                    </div>
                                    <ArrowRight className="h-4 w-4 shrink-0 text-muted-foreground transition-transform group-hover:translate-x-0.5" />
                                </Button>
                            );
                        })}
                    </div>
                </div>

                <Separator className="my-4" />

                <div className="space-y-2">
                    <h3 className="text-sm font-semibold tracking-wide text-muted-foreground uppercase">
                        {t('dashboard.quick_actions.operations')}
                    </h3>
                    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                        {secondaryActions.map((action) => {
                            const Icon = action.icon;

                            return (
                                <Button
                                    key={action.id}
                                    variant="ghost"
                                    onClick={() => handleActionClick(action)}
                                    className="relative h-auto min-h-[92px] rounded-xl border border-border/70 bg-background/60 p-3 flex flex-col items-start gap-2 text-foreground hover:text-foreground focus:text-foreground hover:bg-muted/50 hover:border-primary/30 transition-all duration-200"
                                >
                                    {action.badge && (
                                        <Badge className="absolute top-2 right-2 h-5 min-w-5 px-1.5 flex items-center justify-center text-xs bg-warning/10 text-warning border-warning/30">
                                            {action.badge}
                                        </Badge>
                                    )}
                                    <div className={cn(
                                        "rounded-lg p-2",
                                        TONE_ICON[action.variant === 'warning' ? 'waiting' : 'record']
                                    )}>
                                        <Icon className="h-4 w-4" />
                                    </div>
                                    <span className="text-xs font-semibold text-left leading-tight break-words whitespace-normal">
                                        {action.title}
                                    </span>
                                </Button>
                            );
                        })}
                    </div>
                </div>
            </div>

            {/* Pending Items */}
            {pendingItems.length > 0 && (
                <Card className="border border-warning/40 bg-warning/5 rounded-xl shadow-sm">
                    <CardHeader className="pb-3">
                        <div className="flex items-center justify-between">
                            <div className="flex items-center gap-2">
                                <AlertCircle className="h-5 w-5 text-warning" />
                                <CardTitle className="text-base font-semibold">
                                    {t('dashboard.pending_items.title')}
                                </CardTitle>
                            </div>
                            <Link
                                to="/approvals"
                                className="text-sm text-primary hover:text-primary/80 flex items-center gap-1"
                            >
                                {t('dashboard.pending_items.view_all')}
                                <ArrowRight className="h-3 w-3" />
                            </Link>
                        </div>
                    </CardHeader>
                    <CardContent>
                        <div className="space-y-3">
                            {pendingItems.map((item) => (
                                <div key={`${item.type}-${item.id}`} className="flex items-center justify-between p-3 bg-card rounded-lg border border-warning/30">
                                    <div className="flex items-center gap-3">
                                        <div className="p-2 bg-warning/10 rounded-lg">
                                            {item.type === 'approval' && <ListChecks className="h-4 w-4 text-warning" />}
                                            {item.type === 'expense' && <DollarSign className="h-4 w-4 text-warning" />}
                                            {item.type === 'invoice' && <FileText className="h-4 w-4 text-warning" />}
                                        </div>
                                        <div>
                                            <div className="font-medium text-sm">{item.title}</div>
                                            {item.amount != null && (
                                                <div className="text-xs text-muted-foreground">
                                                    <CurrencyDisplay amount={item.amount} currency={item.currency} />
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        {item.priority === 'high' && (
                                            <Badge variant="destructive" className="text-xs">High</Badge>
                                        )}
                                        <Button size="sm" variant="outline" className="text-xs" onClick={() => navigate('/approvals')}>
                                            {t('dashboard.pending_items.review')}
                                        </Button>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </CardContent>
                </Card>
            )}
        </div>
    );
}
