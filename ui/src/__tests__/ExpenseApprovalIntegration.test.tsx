import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi, expect, it, beforeEach, describe } from 'vitest';
import { render } from '../test/test-utils';
import ExpensesNew from '../pages/ExpensesNew';
import ExpensesEdit from '../pages/ExpensesEdit';
import * as api from '../lib/api';
import { toast } from 'sonner';

// Mock the API
vi.mock('../lib/api', () => ({
  expenseApi: {
    createExpense: vi.fn(),
    updateExpense: vi.fn(),
    getExpense: vi.fn(),
    listAttachments: vi.fn(),
    uploadReceipt: vi.fn(),
  },
  approvalApi: {
    submitForApproval: vi.fn(),
    getApprovers: vi.fn(),
  },
  linkApi: {
    getInvoicesBasic: vi.fn(),
  }
}));

// Mock react-router-dom
vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom');
  return {
    ...actual,
    useParams: () => ({ id: '123' }),
    useNavigate: () => vi.fn(),
  };
});

// Mock sonner
vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}));

// Mock feature context
vi.mock('../contexts/FeatureContext', () => ({
  useFeatures: () => ({
    isFeatureEnabled: vi.fn(() => true),
  }),
  FeatureProvider: ({ children }: { children: React.ReactNode }) => children,
}));

// Mock AI notification
vi.mock('../lib/ai-notification', () => ({
  addAINotification: vi.fn(),
}));

// Mock components that might be complex
vi.mock('../components/inventory/InventoryPurchaseForm', () => ({
  InventoryPurchaseForm: ({ onPurchaseItemsChange }: any) => (
    <div data-testid="inventory-purchase-form">
      <button onClick={() => onPurchaseItemsChange([])}>Mock Purchase Form</button>
    </div>
  ),
}));

vi.mock('../components/inventory/InventoryConsumptionForm', () => ({
  InventoryConsumptionForm: ({ onConsumptionItemsChange }: any) => (
    <div data-testid="inventory-consumption-form">
      <button onClick={() => onConsumptionItemsChange([])}>Mock Consumption Form</button>
    </div>
  ),
}));

type User = ReturnType<typeof userEvent.setup>;

async function chooseApprover(user: User, name: RegExp) {
  (await screen.findByRole('combobox', { name: /select approver/i })).focus();
  await user.keyboard('{Enter}');
  (await screen.findByRole('option', { name })).focus();
  await user.keyboard('{Enter}');
}

// Fill in a new expense, ask for approval and save it; returns the dialog that follows.
async function createForApproval(user: User, amount: string) {
  const amountInput = await screen.findByDisplayValue('0');
  await user.clear(amountInput);
  await user.type(amountInput, amount);
  await user.click(screen.getByLabelText('Submit this expense for approval after creation'));
  await chooseApprover(user, /John Doe/);
  await user.click(screen.getByRole('button', { name: 'Create & Submit for Approval' }));
  return within(await screen.findByRole('dialog', { name: 'Submit for Approval' }));
}

const saveButtons = () => screen.getAllByRole('button', { name: 'Save & Submit for Approval' });

const renderWithRouter = (component: React.ReactElement) => {
  return render(component);
};

// Also remove the BrowserRouter import since it's now handled by renderWithProviders

describe('Expense Approval Integration', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (api.linkApi.getInvoicesBasic as any).mockResolvedValue([]);
    (api.expenseApi.createExpense as any).mockResolvedValue({ id: 123 });
    (api.expenseApi.updateExpense as any).mockResolvedValue({});
    (api.expenseApi.getExpense as any).mockResolvedValue({
      id: 123,
      amount: 100,
      currency: 'USD',
      category: 'Travel',
      status: 'recorded',
      expense_date: '2024-01-15',
    });
    (api.expenseApi.listAttachments as any).mockResolvedValue([]);
    (api.approvalApi.submitForApproval as any).mockResolvedValue([
      { id: 1, expense_id: 123, status: 'pending', approval_level: 1 }
    ]);
    (api.approvalApi.getApprovers as any).mockResolvedValue([
      { id: 456, name: 'John Doe', email: 'john@example.com' },
      { id: 789, name: 'Jane Smith', email: 'jane@example.com' }
    ]);
  });

  describe('ExpensesNew with Approval', () => {
    it('shows approval submission option', async () => {
      renderWithRouter(<ExpensesNew />);

      await waitFor(() => {
        expect(screen.getByText('Approval Workflow')).toBeInTheDocument();
      });

      expect(screen.getByLabelText('Submit this expense for approval after creation')).toBeInTheDocument();
    });

    it('creates expense and shows approval dialog when approval option is selected', async () => {
      const user = userEvent.setup();
      renderWithRouter(<ExpensesNew />);

      const dialog = await createForApproval(user, '150');

      expect(api.expenseApi.createExpense).toHaveBeenCalledWith(expect.objectContaining({ amount: 150, status: 'recorded' }));
      expect(dialog.getByText('John Doe')).toBeInTheDocument();
      // Nothing is sent for approval until the dialog is confirmed.
      expect(api.approvalApi.submitForApproval).not.toHaveBeenCalled();
    });

    it('validates required fields before showing approval dialog', async () => {
      const user = userEvent.setup();
      renderWithRouter(<ExpensesNew />);

      await waitFor(() => {
        expect(screen.getByText('Approval Workflow')).toBeInTheDocument();
      });

      // Select approval option without filling required fields
      const approvalCheckbox = screen.getByLabelText('Submit this expense for approval after creation');
      await user.click(approvalCheckbox);

      // Try to submit form
      const submitButton = screen.getByText('Create & Submit for Approval');
      await user.click(submitButton);

      // Should not create expense or show dialog due to validation
      expect(api.expenseApi.createExpense).not.toHaveBeenCalled();
      expect(screen.queryByText('Submit for Approval')).not.toBeInTheDocument();
    });

    it('submits expense for approval with notes', async () => {
      const user = userEvent.setup();
      renderWithRouter(<ExpensesNew />);
      const dialog = await createForApproval(user, '200');

      await user.type(dialog.getByLabelText(/Additional Notes/), 'Urgent client meeting expense');
      await user.click(dialog.getByRole('button', { name: 'Submit for Approval' }));

      await waitFor(() => {
        expect(api.approvalApi.submitForApproval).toHaveBeenCalledWith(123, 456, 'Urgent client meeting expense');
      });
    });
  });

  describe('ExpensesEdit with Approval', () => {
    it('shows approval submission option for non-approved expenses', async () => {
      renderWithRouter(<ExpensesEdit />);

      await waitFor(() => {
        expect(screen.getByText('Approval Workflow')).toBeInTheDocument();
      });

      expect(screen.getByLabelText('Submit this expense for approval after saving changes')).toBeInTheDocument();
    });

    it('hides approval submission option for expenses already in approval workflow', async () => {
      (api.expenseApi.getExpense as any).mockResolvedValue({
        id: 123,
        amount: 100,
        currency: 'USD',
        category: 'Travel',
        status: 'pending_approval',
        expense_date: '2024-01-15',
      });

      renderWithRouter(<ExpensesEdit />);

      await waitFor(() => {
        expect(screen.queryByText('Approval Workflow')).not.toBeInTheDocument();
      });
    });

    it('updates expense and shows approval dialog when approval option is selected', async () => {
      const user = userEvent.setup();
      renderWithRouter(<ExpensesEdit />);

      await user.click(await screen.findByLabelText('Submit this expense for approval after saving changes'));
      saveButtons().forEach((button) => expect(button).toBeDisabled());
      await chooseApprover(user, /Jane Smith/);
      await user.click(saveButtons()[0]);

      const dialog = within(await screen.findByRole('dialog', { name: 'Submit for Approval' }));
      expect(api.expenseApi.updateExpense).toHaveBeenCalledWith(123, expect.objectContaining({ amount: 100, status: 'recorded' }));
      expect(dialog.getByText('Jane Smith')).toBeInTheDocument();
    });

    it('validates inventory consumption items before approval submission', async () => {
      const user = userEvent.setup();
      renderWithRouter(<ExpensesEdit />);

      await user.click(await screen.findByLabelText('This expense is for consuming inventory items'));
      await user.click(screen.getByLabelText('Submit this expense for approval after saving changes'));
      await chooseApprover(user, /John Doe/);
      await user.click(saveButtons()[0]);

      expect(toast.error).toHaveBeenCalledWith('Inventory consumption must include at least one item');
      expect(api.expenseApi.updateExpense).not.toHaveBeenCalled();
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  describe('Approval Dialog Interaction', () => {
    it('handles approval submission errors gracefully', async () => {
      const user = userEvent.setup();
      (api.approvalApi.submitForApproval as any).mockRejectedValue(new Error('Network error'));
      renderWithRouter(<ExpensesNew />);
      const dialog = await createForApproval(user, '100');

      await user.click(dialog.getByRole('button', { name: 'Submit for Approval' }));

      await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Network error'));
      expect(screen.getByRole('dialog', { name: 'Submit for Approval' })).toBeInTheDocument();
    });

    it('closes dialog and navigates on successful approval submission', async () => {
      const user = userEvent.setup();
      const back = vi.spyOn(window.history, 'back').mockImplementation(() => {});
      renderWithRouter(<ExpensesNew />);
      const dialog = await createForApproval(user, '100');
      expect(back).not.toHaveBeenCalled();

      await user.click(dialog.getByRole('button', { name: 'Submit for Approval' }));

      await waitFor(() => expect(back).toHaveBeenCalled());
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });
});
