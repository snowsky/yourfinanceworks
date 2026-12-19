import { render, screen, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi, describe, it, expect } from 'vitest';
import { ReportTypeSelector } from '../reports/ReportTypeSelector';

const navigate = vi.fn();
vi.mock('react-router-dom', async (orig) => ({ ...(await orig<any>()), useNavigate: () => navigate }));

const types = [{ type: 'client', name: 'Client Reports', description: 'd', available_filters: [], available_columns: [], default_columns: [] }];

describe('ReportTypeSelector selectOnly', () => {
  it('selects without leaving the page and hides the accounting export card', () => {
    const onTypeSelect = vi.fn();
    render(<MemoryRouter><ReportTypeSelector reportTypes={types} selectedType={null} onTypeSelect={onTypeSelect} selectOnly /></MemoryRouter>);
    fireEvent.click(screen.getByText('Client Reports'));
    expect(onTypeSelect).toHaveBeenCalledWith('client');
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.queryByText(/accounting/i)).toBeNull();
  });

  it('still opens the report page and shows the accounting card by default', () => {
    navigate.mockClear();
    render(<MemoryRouter><ReportTypeSelector reportTypes={types} selectedType={null} onTypeSelect={vi.fn()} /></MemoryRouter>);
    expect(screen.getAllByText(/accounting/i).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText('Client Reports'));
    expect(navigate).toHaveBeenCalledWith('/reports/client');
  });
});
