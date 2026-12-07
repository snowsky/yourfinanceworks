import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';

import { useConfirm } from '../confirm-dialog';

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
