import React, { useState, useEffect } from 'react';
import { Bell, X, CheckCircle, AlertCircle, Clock, UserPlus } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';

export interface Notification {
  id: string;
  type: 'success' | 'error' | 'processing' | 'join_request';
  title: string;
  message: string;
  timestamp: Date;
  read: boolean;
  actionUrl?: string;
}

interface NotificationBellProps {
  notifications: Notification[];
  onMarkAsRead: (id: string) => void;
  onClearAll: () => void;
  onHide?: () => void;
}

export function NotificationBell({ notifications, onMarkAsRead, onClearAll, onHide }: NotificationBellProps) {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const [isOpen, setIsOpen] = useState(false);
  const [hasNewNotifications, setHasNewNotifications] = useState(false);

  // Auto-hide old notifications (older than 1 hour)
  const recentNotifications = notifications.filter(n => {
    const hourAgo = new Date(Date.now() - 60 * 60 * 1000);
    return n.timestamp > hourAgo;
  });

  const displayNotifications = recentNotifications;
  const unreadCount = displayNotifications.filter(n => !n.read).length;

  // Show animation when new notifications arrive
  useEffect(() => {
    if (unreadCount > 0) {
      setHasNewNotifications(true);
      const timer = setTimeout(() => setHasNewNotifications(false), 2000);
      return () => clearTimeout(timer);
    }
  }, [unreadCount]);

  // Return null after all hooks have been called
  if (recentNotifications.length === 0) return null;

  const getIcon = (type: Notification['type']) => {
    switch (type) {
      case 'success':
        return <CheckCircle className="w-4 h-4 text-success" />;
      case 'error':
        return <AlertCircle className="w-4 h-4 text-destructive" />;
      case 'processing':
        return <Clock className="w-4 h-4 text-primary" />;
      case 'join_request':
        return <UserPlus className="w-4 h-4 text-purple-600 dark:text-purple-400" />;
    }
  };

  const handleNotificationClick = (notification: Notification) => {
    onMarkAsRead(notification.id);
    if (notification.actionUrl) {
      setIsOpen(false);
      navigate(notification.actionUrl);
    }
  };

  const formatTime = (date: Date) => {
    return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  };

  const panelId = 'notification-panel';
  const bellLabel = unreadCount > 0
    ? t('notification_bell.aria_label_unread', { count: unreadCount })
    : t('notification_bell.aria_label');

  return (
    <div
      className="fixed bottom-6 left-1/2 transform -translate-x-1/2 z-50"
      onKeyDown={(e) => {
        if (e.key === 'Escape' && isOpen) setIsOpen(false);
      }}
    >
      {/* Notification Bell Button */}
      <div className="relative">
        <Button
          onClick={() => setIsOpen(!isOpen)}
          size="lg"
          className="rounded-full shadow-lg transition-colors"
          aria-label={bellLabel}
          aria-expanded={isOpen}
          aria-haspopup="dialog"
          aria-controls={isOpen ? panelId : undefined}
        >
          <Bell aria-hidden="true" className={`w-5 h-5 ${hasNewNotifications ? 'animate-pulse motion-reduce:animate-none' : ''}`} />
          {unreadCount > 0 && (
            <Badge 
              variant="destructive" 
              className="absolute -top-2 -right-2 h-5 w-5 rounded-full p-0 flex items-center justify-center text-xs"
              aria-hidden="true"
            >
              {unreadCount > 9 ? '9+' : unreadCount}
            </Badge>
          )}
        </Button>
      </div>

      {/* Announce new notifications to screen readers */}
      <div role="status" aria-live="polite" className="sr-only">
        {unreadCount > 0 ? t('notification_bell.aria_label_unread', { count: unreadCount }) : ''}
      </div>

      {/* Notification Panel */}
      {isOpen && (
        <Card
          id={panelId}
          role="dialog"
          aria-label={t('notification_bell.title')}
          className="absolute bottom-16 left-1/2 transform -translate-x-1/2 w-80 max-h-96 overflow-hidden shadow-xl animate-in slide-in-from-bottom-2 bg-card border-border"
        >
          <div className="flex items-center justify-between p-4 border-b">
            <h3 className="font-semibold text-sm text-foreground">{t('notification_bell.title')}</h3>
            <div className="flex items-center gap-2">
              {displayNotifications.length > 0 && (
                <>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={onClearAll}
                    className="text-xs"
                  >
                    {t('notification_bell.clear_all')}
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={onHide}
                    className="text-xs"
                  >
                    {t('notification_bell.hide')}
                  </Button>
                </>
              )}
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setIsOpen(false)}
                aria-label={t('notification_bell.close')}
              >
                <X aria-hidden="true" className="w-4 h-4" />
              </Button>
            </div>
          </div>
          
          <CardContent className="p-0 max-h-80 overflow-y-auto">
            {displayNotifications.length === 0 ? (
                  <div className="p-4 text-center text-sm text-muted-foreground">
                {t('notification_bell.empty')}
              </div>
            ) : (
              <div className="space-y-0">
                {displayNotifications.map((notification) => (
                  <button
                    type="button"
                    key={notification.id}
                    className={`block w-full text-left p-4 border-b last:border-b-0 cursor-pointer hover:bg-muted focus-visible:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset transition-colors ${
                      !notification.read ? 'bg-primary/10' : ''
                    }`}
                    onClick={() => handleNotificationClick(notification)}
                  >
                    <div className="flex items-start gap-3">
                      {getIcon(notification.type)}
                      <div className="flex-1 min-w-0">
                        <div className="flex items-center justify-between">
                          <p className="text-sm font-medium text-foreground truncate">
                            {notification.title}
                          </p>
                          <time className="text-xs text-muted-foreground" dateTime={notification.timestamp.toISOString()}>
                            {formatTime(notification.timestamp)}
                          </time>
                        </div>
                        <p className="text-xs text-muted-foreground mt-1">
                          {notification.message}
                        </p>
                        {!notification.read && (
                          <>
                            <div aria-hidden="true" className="w-2 h-2 bg-primary rounded-full mt-2"></div>
                            <span className="sr-only">{t('notification_bell.unread')}</span>
                          </>
                        )}
                      </div>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
