import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';

import { useConfirm } from '../confirm-dialog';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '../dropdown-menu';
import { ContextMenu, ContextMenuContent, ContextMenuItem, ContextMenuTrigger } from '../context-menu';

function Harness({ onResult, destructive = false }: { onResult: (v: boolean) => void; destructive?: boolean }) {
  const { confirm, confirmDialog } = useConfirm();
  return (
    <>
      <button
        onClick={async () =>
          onResult(await confirm({ title: 'Delete it?', description: 'Line 1\nLine 2', confirmText: 'Delete', destructive }))
        }
      >
        trigger
      </button>
      {confirmDialog}
    </>
  );
}

function MenuHarness({ kind, onResult }: { kind: 'dropdown' | 'context'; onResult: (v: boolean) => void }) {
  const { confirm, confirmDialog } = useConfirm();
  const onDelete = async () => onResult(await confirm({ title: 'Delete it?', confirmText: 'Delete', destructive: true }));
  return (
    <>
      {kind === 'dropdown' ? (
        <DropdownMenu>
          <DropdownMenuTrigger>open menu</DropdownMenuTrigger>
          <DropdownMenuContent>
            <DropdownMenuItem onClick={onDelete}>delete item</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      ) : (
        <ContextMenu>
          <ContextMenuTrigger>context area</ContextMenuTrigger>
          <ContextMenuContent>
            <ContextMenuItem onClick={onDelete}>delete item</ContextMenuItem>
          </ContextMenuContent>
        </ContextMenu>
      )}
      <button>other page button</button>
      {confirmDialog}
    </>
  );
}

const openMenu = async (kind: 'dropdown' | 'context') => {
  if (kind === 'dropdown') {
    const trigger = screen.getByText('open menu');
    trigger.focus();
    fireEvent.keyDown(trigger, { key: 'Enter' });
  } else {
    fireEvent.contextMenu(screen.getByText('context area'));
  }
  return screen.findByRole('menuitem', { name: 'delete item' });
};

describe.each(['dropdown', 'context'] as const)('useConfirm opened from a %s menu item', (kind) => {
  it.each(['cancel', 'confirm'] as const)('leaves the page interactive after %s', async (outcome) => {
    const onResult = vi.fn();
    render(<MenuHarness kind={kind} onResult={onResult} />);

    fireEvent.click(await openMenu(kind));

    const dialog = await screen.findByRole('alertdialog');
    await waitFor(() => expect(screen.queryByRole('menu')).not.toBeInTheDocument());
    // Sanity check: the modal layer really is blocking the page while open,
    // so the assertions below are not vacuous.
    expect(document.body.style.pointerEvents).toBe('none');

    fireEvent.click(within(dialog).getByRole('button', { name: outcome === 'cancel' ? 'common.cancel' : 'Delete' }));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(outcome === 'confirm'));
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    await waitFor(() => expect(document.body.style.pointerEvents).not.toBe('none'));

    const other = screen.getByText('other page button');
    expect(other.closest('[aria-hidden="true"]')).toBeNull();
    other.focus();
    expect(document.activeElement).toBe(other);
  });
});

describe('useConfirm', () => {
  it('resolves true when the action is confirmed', async () => {
    const onResult = vi.fn();
    render(<Harness onResult={onResult} />);
    fireEvent.click(screen.getByText('trigger'));

    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Delete it?');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(true));
    expect(onResult).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
  });

  it('resolves false when cancelled', async () => {
    const onResult = vi.fn();
    render(<Harness onResult={onResult} />);
    fireEvent.click(screen.getByText('trigger'));

    const dialog = await screen.findByRole('alertdialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'common.cancel' }));

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(false));
    expect(onResult).toHaveBeenCalledTimes(1);
  });

  it('resolves false when dismissed with Escape', async () => {
    const onResult = vi.fn();
    render(<Harness onResult={onResult} />);
    fireEvent.click(screen.getByText('trigger'));

    const dialog = await screen.findByRole('alertdialog');
    fireEvent.keyDown(dialog, { key: 'Escape' });

    await waitFor(() => expect(onResult).toHaveBeenCalledWith(false));
  });

  it('styles the confirm button as destructive when requested', async () => {
    render(<Harness onResult={vi.fn()} destructive />);
    fireEvent.click(screen.getByText('trigger'));

    const dialog = await screen.findByRole('alertdialog');
    expect(within(dialog).getByRole('button', { name: 'Delete' }).className).toContain('bg-destructive');
  });
});
