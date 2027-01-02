import { useState, useEffect, useRef } from "react";
import { Badge } from "@/components/ui/badge";
import { Loader2, FileText, Users, Package, CheckCircle, Bell, Calendar, TrendingUp, type LucideIcon } from "lucide-react";
import { toast } from "sonner";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { formatDate } from "@/lib/utils";
import { activityApi, ActivityItem } from "@/lib/api";
import { formatCurrencySync } from "@/utils/dashboard";

// Same money roles as the metric cards: green in, clay out, amber waiting, blue-teal records
const ACTIVITY_STYLE: Record<string, { icon: LucideIcon; tone: string; badge: string }> = {
  invoice: { icon: FileText, tone: 'bg-success/10 text-success', badge: 'invoice' },
  expense: { icon: TrendingUp, tone: 'bg-outflow/10 text-outflow', badge: 'expense' },
  approval: { icon: CheckCircle, tone: 'bg-warning/10 text-warning', badge: 'approval' },
  reminder: { icon: Bell, tone: 'bg-warning/10 text-warning', badge: 'reminder' },
  client: { icon: Users, tone: 'bg-info/10 text-info', badge: 'client' },
  inventory: { icon: Package, tone: 'bg-info/10 text-info', badge: 'inventory' },
  report: { icon: Calendar, tone: 'bg-info/10 text-info', badge: 'report' },
};
const DEFAULT_ACTIVITY_STYLE = { icon: FileText, tone: 'bg-muted text-muted-foreground', badge: 'activity' };

interface RecentActivityProps {
  refreshKey?: number;
}

export function RecentActivity({ refreshKey }: RecentActivityProps) {
  const { t } = useTranslation();
  const [activities, setActivities] = useState<ActivityItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const isFirstLoad = useRef(true);

  const getActivityIcon = (type: ActivityItem['type']) => {
    const { icon: Icon, tone } = ACTIVITY_STYLE[type] ?? DEFAULT_ACTIVITY_STYLE;
    return (
      <div className={`mt-0.5 p-1.5 rounded-md flex-shrink-0 ${tone}`}>
        <Icon className="h-3.5 w-3.5" />
      </div>
    );
  };

  const getActivityBadge = (type: ActivityItem['type'], status?: string) => {
    if (status) {
      switch (status) {
        case 'paid': case 'approved': case 'completed':
          return <Badge className="text-[10px] px-1.5 py-0 bg-success/10 text-success border-0">{t('dashboard.activity.badges.completed')}</Badge>;
        case 'pending': case 'draft':
          return <Badge className="text-[10px] px-1.5 py-0 bg-warning/10 text-warning border-0">{t('dashboard.activity.badges.pending')}</Badge>;
        case 'partially_paid':
          return <Badge className="text-[10px] px-1.5 py-0 bg-warning/10 text-warning border-0">{t('dashboard.chart.partially_paid', 'Partially paid')}</Badge>;
        case 'overdue': case 'rejected':
          return <Badge className="text-[10px] px-1.5 py-0 bg-destructive/10 text-destructive border-0">{t('dashboard.activity.badges.attention')}</Badge>;
        default:
          return <Badge className="text-[10px] px-1.5 py-0 bg-muted text-muted-foreground border-0">{status}</Badge>;
      }
    }

    const { tone, badge } = ACTIVITY_STYLE[type] ?? DEFAULT_ACTIVITY_STYLE;
    return <Badge className={`text-[10px] px-1.5 py-0 border-0 ${tone}`}>{t(`dashboard.activity.badges.${badge}`)}</Badge>;
  };

  const fetchActivities = async (firstLoad: boolean) => {
    if (firstLoad) setLoading(true);
    else setIsRefreshing(true);

    try {
      const recentActivities = await activityApi.getRecentActivities(8);
      setActivities(recentActivities);
    } catch (error) {
      console.error("Failed to fetch recent activities:", error);
      toast.error(t('dashboard.activity.failed_to_load'));
      setActivities([]);
    } finally {
      setLoading(false);
      setIsRefreshing(false);
    }
  };

  useEffect(() => {
    const first = isFirstLoad.current;
    isFirstLoad.current = false;
    fetchActivities(first);
  }, [refreshKey]);

  return (
    <div className="relative h-full flex flex-col">
      {/* Subtle refresh indicator */}
      {isRefreshing && (
        <div className="absolute top-0 left-0 right-0 h-0.5 bg-primary/20 rounded-full overflow-hidden z-10">
          <div className="h-full bg-primary/60 animate-[shimmer_1.2s_ease-in-out_infinite] w-1/3 rounded-full" />
        </div>
      )}

      <div className="flex-1 min-h-0">
        {loading ? (
          <div className="flex justify-center items-center h-full">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : activities.length > 0 ? (
          <div className="h-full overflow-y-auto pr-1 -mr-1">
            {activities.map((activity, i) => (
              <div
                key={activity.id}
                className={`flex items-start gap-3 py-3 px-1 transition-colors hover:bg-muted/40 rounded-lg ${i < activities.length - 1 ? 'border-b border-border/50' : ''}`}
              >
                {getActivityIcon(activity.type)}
                <div className="flex-1 min-w-0">
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex-1 min-w-0">
                      <div className="font-medium text-sm leading-snug truncate">
                        {activity.link ? (
                          <Link to={activity.link} className="hover:text-primary transition-colors">
                            {activity.title}
                          </Link>
                        ) : (
                          activity.title
                        )}
                      </div>
                      {activity.description && (
                        <div className="text-xs text-muted-foreground mt-0.5 truncate">
                          {activity.description}
                        </div>
                      )}
                      <div className="flex items-center gap-2 mt-1">
                        <span className="text-[11px] text-muted-foreground">
                          {formatDate(activity.timestamp)}
                        </span>
                        {activity.amount && (
                          <span className="text-[11px] font-medium text-foreground/80">
                            {formatCurrencySync(activity.amount, activity.currency)}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex-shrink-0 mt-0.5">
                      {getActivityBadge(activity.type, activity.status)}
                    </div>
                  </div>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="flex flex-col items-center justify-center h-full text-center gap-2">
            <Calendar className="h-10 w-10 text-muted-foreground/40" />
            <p className="text-sm font-medium text-muted-foreground">{t('dashboard.activity.no_recent_activity')}</p>
            <p className="text-xs text-muted-foreground">
              {t('dashboard.activity.activity_will_appear')}
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
