import { describe, it, expect, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { InAppNotifications } from '../InAppNotifications';

// Mock the API the component fetches from so we can inject a notification.
vi.mock('@/lib/api', () => ({
  reminderApi: {
    getUnreadNotificationCount: vi.fn().mockResolvedValue({ count: 1 }),
    getRecentNotifications: vi.fn().mockResolvedValue({
      items: [
        {
          id: 1,
          notification_type: 'anomaly_alert',
          subject: 'High-risk anomaly on invoice #42',
          message: 'duplicate billing',
          is_read: false,
          scheduled_for: new Date().toISOString(),
        },
      ],
    }),
    markNotificationAsRead: vi.fn().mockResolvedValue({}),
    markAllNotificationsAsRead: vi.fn().mockResolvedValue({}),
    dismissNotification: vi.fn().mockResolvedValue({}),
  },
}));

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{location.pathname + location.search}</div>;
}

describe('InAppNotifications anomaly routing', () => {
  it('routes an anomaly_alert notification to the Slice-1 drawer via the router', async () => {
    render(
      <MemoryRouter initialEntries={['/']}>
        <InAppNotifications />
        <LocationProbe />
      </MemoryRouter>,
    );
    // Open the popover, then click the notification.
    fireEvent.click(await screen.findByRole('button'));
    const item = await screen.findByText(/duplicate billing/i);
    fireEvent.click(item);
    await waitFor(() => {
      expect(screen.getByTestId('location')).toHaveTextContent('/anomalies?selected=42');
    });
  });
});
