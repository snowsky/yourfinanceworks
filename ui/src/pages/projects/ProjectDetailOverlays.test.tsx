import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import ProjectDetailInternal from './ProjectDetailInternal';

const deletes = vi.hoisted(() => ({ task: vi.fn(), entry: vi.fn() }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));
vi.mock('@/contexts/TimerContext', () => ({
  useTimer: () => ({ active: null, startTimer: vi.fn() }),
}));
vi.mock('@/plugins/time_tracking/plugin/ui/profitability-hooks', () => ({
  useCostAccess: () => ({ allowed: false }),
}));
vi.mock('@/plugins/time_tracking/plugin/ui/components/ProjectProfitability', () => ({
  ProjectProfitability: () => null,
}));
vi.mock('@/plugins/time_tracking/plugin/ui/components/SearchableClientSelect', () => ({
  SearchableClientSelect: () => null,
}));
vi.mock('@/plugins/time_tracking/plugin/ui/hooks', () => {
  const task = { id: 8, name: 'Draft proposal', kanban_status: 'todo' };
  const mutation = () => ({ mutate: vi.fn(), mutateAsync: vi.fn() });

  return {
    useProject: () => ({ data: { id: 1, name: 'Website', currency: 'USD', status: 'active' } }),
    useProjectTasks: () => ({ data: [task] }),
    useProjectSummary: () => ({}),
    useTimeEntries: () => ({ data: [{ id: 5, project_id: 1, description: 'Kickoff call', hours: 1.5, billable: true, invoiced: false, started_at: '2026-12-01T10:00:00Z' }] }),
    useUnbilledItems: () => ({}),
    useCreateInvoiceFromProject: mutation,
    useDeleteTimeEntry: () => ({ mutate: deletes.entry }),
    useDeleteTask: () => ({ mutate: deletes.task }),
    useUpdateTimeEntry: mutation,
    useUpdateProject: mutation,
    useCreateTask: mutation,
    useUpdateTask: mutation,
    useCreateCustomField: mutation,
    useReorderKanbanTasks: mutation,
    useProjectKanban: () => ({
      data: { columns: [{ key: 'todo', label: 'To Do', position: 0 }], custom_fields: [], tasks: [task] },
    }),
  };
});

function renderProject() {
  render(
    <MemoryRouter initialEntries={['/projects/1']}>
      <Routes>
        <Route path="/projects/:id" element={<ProjectDetailInternal />} />
      </Routes>
    </MemoryRouter>,
  );
}

it('moves focus to the timer dialog and restores it on Escape', async () => {
  const user = userEvent.setup();
  renderProject();
  const trigger = screen.getByRole('button', { name: 'Start Timer' });
  await user.click(trigger);

  const dialog = screen.getByRole('dialog', { name: 'Start Timer' });
  expect(within(dialog).getByRole('combobox', { name: /Task/ })).toHaveFocus();
  expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull();

  await user.keyboard('{Escape}');
  await waitFor(() => expect(trigger).toHaveFocus());
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('moves focus to the task editor and restores focus to the same card', async () => {
  const user = userEvent.setup();
  renderProject();
  await user.click(screen.getByRole('button', { name: 'tabs.kanban' }));
  const trigger = screen.getByRole('button', { name: 'Draft proposal' });
  await user.click(trigger);

  const dialog = screen.getByRole('dialog', { name: 'Task Details' });
  expect(within(dialog).getByRole('textbox', { name: 'Task name' })).toHaveFocus();

  await user.keyboard('{Escape}');
  await waitFor(() => expect(trigger).toHaveFocus());
  expect(screen.queryByRole('dialog')).toBeNull();
});

it.each([
  ['tabs.tasks', 'common.delete: Draft proposal', 'task', 8],
  ['tabs.time_entries', 'Delete entry', 'entry', 5],
] as const)('asks before deleting from %s', async (tab, name, kind, id) => {
  const user = userEvent.setup();
  renderProject();
  await user.click(screen.getByRole('button', { name: tab }));
  await user.click(screen.getByRole('button', { name }));
  await user.click(await screen.findByRole('button', { name: 'common.cancel' }));
  expect(deletes[kind]).not.toHaveBeenCalled();

  await user.click(screen.getByRole('button', { name }));
  await user.click(await screen.findByRole('button', { name: 'common.delete' }));
  await waitFor(() => expect(deletes[kind]).toHaveBeenCalledWith(id));
});
