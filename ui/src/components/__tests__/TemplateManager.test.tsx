import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { vi, describe, it, expect, beforeEach } from 'vitest';
import { TemplateManager } from '../reports/TemplateManager';
import { reportApi } from '@/lib/api';

// Mock the API
vi.mock('@/lib/api', () => ({
  reportApi: {
    getTemplates: vi.fn(),
    deleteTemplate: vi.fn(),
    createTemplate: vi.fn(),
  },
}));

vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: { id: 1 } }) }));

// Mock toast
vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}));

// Mock child components
vi.mock('../reports/TemplateForm', () => ({
  TemplateForm: ({ onSuccess, onCancel }: any) => (
    <div data-testid="template-form">
      <button onClick={onSuccess}>Save</button>
      <button onClick={onCancel}>Cancel</button>
    </div>
  ),
}));

vi.mock('../reports/TemplateGenerateDialog', () => ({
  TemplateGenerateDialog: ({ template, open, onOpenChange }: any) => (
    open ? (
      <div data-testid="template-generate-dialog">
        <span>Generate: {template.name}</span>
        <button onClick={() => onOpenChange(false)}>Close</button>
      </div>
    ) : null
  ),
}));

const mockTemplates = [
  {
    id: 1,
    name: 'Monthly Invoice Report',
    report_type: 'invoice',
    filters: { date_from: '2024-01-01', status: ['paid'] },
    columns: ['number', 'client_name', 'amount'],
    formatting: {},
    is_shared: false,
    user_id: 1,
    created_at: '2024-01-01T00:00:00Z',
    updated_at: '2024-01-01T00:00:00Z',
  },
  {
    id: 2,
    name: 'Client Summary',
    report_type: 'client',
    filters: { include_inactive: false },
    columns: ['name', 'balance'],
    formatting: {},
    is_shared: true,
    user_id: 1,
    created_at: '2024-01-02T00:00:00Z',
    updated_at: '2024-01-02T00:00:00Z',
  },
];

describe('TemplateManager', () => {
  let queryClient: QueryClient;

  beforeEach(() => {
    queryClient = new QueryClient({
      defaultOptions: {
        queries: { retry: false },
        mutations: { retry: false },
      },
    });
    vi.clearAllMocks();
  });

  const renderComponent = () => {
    return render(
      <QueryClientProvider client={queryClient}>
        <TemplateManager />
      </QueryClientProvider>
    );
  };

  it('renders loading state initially', async () => {
    vi.mocked(reportApi.getTemplates).mockImplementation(() => new Promise(() => {}));
    
    const { container } = renderComponent();
    
    expect(screen.getByText('Report Templates')).toBeInTheDocument();
    // Check for loading skeleton cards
    const skeletonCards = container.querySelectorAll('.animate-pulse');
    expect(skeletonCards.length).toBeGreaterThan(0);
  });

  it('renders empty state when no templates exist', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ templates: [], total: 0 });
    
    renderComponent();
    
    await waitFor(() => {
      expect(screen.getByText('No templates yet')).toBeInTheDocument();
      expect(screen.getByText('Create your first report template to get started with automated reporting')).toBeInTheDocument();
    });
  });

  it('renders templates when they exist', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      expect(screen.getByText('Monthly Invoice Report')).toBeInTheDocument();
      expect(screen.getByText('Client Summary')).toBeInTheDocument();
      expect(screen.getByText('Invoice Report')).toBeInTheDocument();
      expect(screen.getByText('Client Report')).toBeInTheDocument();
    });
  });

  it('shows shared badge for shared templates', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      const sharedBadges = screen.getAllByText('Shared');
      expect(sharedBadges).toHaveLength(1);
    });
  });

  it('opens create dialog when create button is clicked', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      const createButton = screen.getByRole('button', { name: /create template/i });
      fireEvent.click(createButton);
    });
    
    expect(screen.getByText('Create Report Template')).toBeInTheDocument();
    expect(screen.getByTestId('template-form')).toBeInTheDocument();
  });

  it('opens generate dialog when generate button is clicked', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      const generateButtons = screen.getAllByText('Generate');
      fireEvent.click(generateButtons[0]);
    });
    
    expect(screen.getByTestId('template-generate-dialog')).toBeInTheDocument();
    expect(screen.getByText('Generate: Monthly Invoice Report')).toBeInTheDocument();
  });

  const show = async (templates = mockTemplates) => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ templates, total: templates.length } as any);
    const { container } = renderComponent();
    await screen.findByText(templates[0].name);
    const openMenu = () => fireEvent.pointerDown(
      container.querySelector('[aria-haspopup="menu"]')!, { button: 0, ctrlKey: false });
    return { openMenu };
  };

  it('edits a template', async () => {
    await show();

    fireEvent.click(screen.getAllByRole('button', { name: 'Edit template' })[0]);

    expect(screen.getByText('Edit Template')).toBeInTheDocument();
    expect(screen.getByTestId('template-form')).toBeInTheDocument();
  });

  it('duplicates a template as a private copy', async () => {
    vi.mocked(reportApi.createTemplate).mockResolvedValue({ ...mockTemplates[1], id: 3 } as any);
    const { openMenu } = await show([mockTemplates[1]]);

    openMenu();
    fireEvent.click(await screen.findByText('Duplicate'));

    await waitFor(() => expect(reportApi.createTemplate).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Client Summary (Copy)', report_type: 'client', is_shared: false })
    ));
  });

  it('deletes a template only after confirmation', async () => {
    vi.mocked(reportApi.deleteTemplate).mockResolvedValue(undefined as any);
    const { openMenu } = await show();

    openMenu();
    fireEvent.click(await screen.findByText('Delete'));
    expect(reportApi.deleteTemplate).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(vi.mocked(reportApi.deleteTemplate).mock.calls[0][0]).toBe(1));
  });

  it("does not offer to edit or delete someone else's shared template", async () => {
    const { openMenu } = await show([{ ...mockTemplates[1], user_id: 2 }]);

    expect(screen.queryByRole('button', { name: 'Edit template' })).not.toBeInTheDocument();
    openMenu();
    expect(await screen.findByText('Duplicate')).toBeInTheDocument();
    expect(screen.queryByText('Edit')).not.toBeInTheDocument();
    expect(screen.queryByText('Delete')).not.toBeInTheDocument();
  });

  it('displays filter and column information', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      expect(screen.getByText('date from')).toBeInTheDocument();
      expect(screen.getByText('status')).toBeInTheDocument();
      expect(screen.getByText('Columns: 3 selected')).toBeInTheDocument();
      expect(screen.getByText('Columns: 2 selected')).toBeInTheDocument();
    });
  });

  it('shows correct report type colors and labels', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      expect(screen.getByText('Invoice Report')).toBeInTheDocument();
      expect(screen.getByText('Client Report')).toBeInTheDocument();
    });
  });

  it('handles API errors gracefully', async () => {
    vi.mocked(reportApi.getTemplates).mockRejectedValue(new Error('API Error'));
    
    renderComponent();
    
    // Component should still render without crashing
    expect(screen.getByText('Report Templates')).toBeInTheDocument();
  });

  it('closes dialogs when cancel is clicked', async () => {
    vi.mocked(reportApi.getTemplates).mockResolvedValue({ 
      templates: mockTemplates, 
      total: mockTemplates.length 
    });
    
    renderComponent();
    
    await waitFor(() => {
      const createButton = screen.getByRole('button', { name: /create template/i });
      fireEvent.click(createButton);
    });
    
    const cancelButton = screen.getByText('Cancel');
    fireEvent.click(cancelButton);
    
    await waitFor(() => {
      expect(screen.queryByTestId('template-form')).not.toBeInTheDocument();
    });
  });
});