import { render, screen, fireEvent } from '@testing-library/react';
import { vi, describe, it, expect } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { NotificationBell, type Notification } from '../NotificationBell';

// a stable `t`: a new function each render would re-run effects that depend on it
const t = (key: string, opts?: { count?: number }) => (opts?.count !== undefined ? `${key}:${opts.count}` : key);
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t }) }));

const make = (over: Partial<Notification> = {}): Notification => ({
  id: 'n1',
  type: 'success',
  title: 'Invoice processed',
  message: 'INV-1 is ready',
  timestamp: new Date(),
  read: false,
  ...over,
});

function renderBell(notifications: Notification[], handlers: Partial<{ onMarkAsRead: any; onClearAll: any; onHide: any }> = {}) {
  return render(
    <MemoryRouter>
      <NotificationBell
        notifications={notifications}
        onMarkAsRead={handlers.onMarkAsRead ?? vi.fn()}
        onClearAll={handlers.onClearAll ?? vi.fn()}
        onHide={handlers.onHide ?? vi.fn()}
      />
    </MemoryRouter>,
  );
}

describe('NotificationBell accessibility', () => {
  it('renders nothing when there are no recent notifications', () => {
    const { container } = renderBell([]);
    expect(container).toBeEmptyDOMElement();
  });

  it('names the bell button with the unread count and reports its open state', () => {
    renderBell([make(), make({ id: 'n2' }), make({ id: 'n3', read: true })]);
    const button = screen.getByRole('button', { name: 'notification_bell.aria_label_unread:2' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('dialog', { name: 'notification_bell.title' })).toBeInTheDocument();
  });

  it('uses the plain label when everything is read', () => {
    renderBell([make({ read: true })]);
    expect(screen.getByRole('button', { name: 'notification_bell.aria_label' })).toBeInTheDocument();
  });

  it('closes on Escape', () => {
    renderBell([make()]);
    fireEvent.click(screen.getByRole('button', { name: /aria_label_unread/ }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('makes each notification a real button that marks it read, and labels the close button', () => {
    const onMarkAsRead = vi.fn();
    renderBell([make()], { onMarkAsRead });
    fireEvent.click(screen.getByRole('button', { name: /aria_label_unread/ }));
    expect(screen.getByRole('button', { name: 'notification_bell.close' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Invoice processed/ }));
    expect(onMarkAsRead).toHaveBeenCalledWith('n1');
  });

  it('says "unread" to screen readers for an unread item and shows translated actions', () => {
    renderBell([make()]);
    fireEvent.click(screen.getByRole('button', { name: /aria_label_unread/ }));
    expect(screen.getByText('notification_bell.unread')).toHaveClass('sr-only');
    expect(screen.getByRole('button', { name: 'notification_bell.clear_all' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'notification_bell.hide' })).toBeInTheDocument();
  });
});
