import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { ExportFormatSelector } from '../reports/ExportFormatSelector';

const option = (description: RegExp) => screen.getByRole('button', { name: description });
const text = (wanted: string) => (_: string, el: Element | null) => el?.tagName === 'P' && el.textContent === wanted;

describe('ExportFormatSelector', () => {
  const mockOnFormatChange = vi.fn();
  const mockOnExport = vi.fn();

  beforeEach(() => {
    mockOnFormatChange.mockClear();
    mockOnExport.mockClear();
  });

  it('renders all export format options', () => {
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(option(/Professional formatted report/)).toBeInTheDocument();
    expect(option(/Spreadsheet format/)).toBeInTheDocument();
    expect(option(/Simple comma-separated/)).toBeInTheDocument();
    expect(option(/Raw data format/)).toBeInTheDocument();
  });

  it('shows recommended badge for PDF', () => {
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(screen.getByText('Recommended')).toBeInTheDocument();
  });

  it('handles format selection', async () => {
    const user = userEvent.setup();
    
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    await user.click(option(/Spreadsheet format/));
    expect(mockOnFormatChange).toHaveBeenCalledWith('excel');
  });

  it('highlights selected format', () => {
    render(
      <ExportFormatSelector
        selectedFormat="excel"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    const pdfButton = option(/Professional formatted report/);
    const excelButton = option(/Spreadsheet format/);

    expect(pdfButton).not.toHaveClass('bg-primary');
    expect(excelButton).toHaveClass('bg-primary');
  });

  it('shows format-specific details', () => {
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(screen.getByText('PDF Format')).toBeInTheDocument();
    expect(screen.getByText('✓ Professional formatting')).toBeInTheDocument();
    expect(screen.getByText('✓ Company branding')).toBeInTheDocument();
    expect(screen.getByText('✓ Print-ready layout')).toBeInTheDocument();
  });

  it('shows Excel-specific details when Excel is selected', () => {
    render(
      <ExportFormatSelector
        selectedFormat="excel"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(screen.getByText('Excel Format')).toBeInTheDocument();
    expect(screen.getByText('✓ Multiple worksheets')).toBeInTheDocument();
    expect(screen.getByText('✓ Formatted cells')).toBeInTheDocument();
    expect(screen.getByText('✓ Charts and graphs')).toBeInTheDocument();
  });

  it('handles export button click', async () => {
    const user = userEvent.setup();
    
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    await user.click(screen.getByText('Export as PDF'));
    expect(mockOnExport).toHaveBeenCalledTimes(1);
  });

  it('shows loading state', () => {
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={true}
      />
    );

    expect(screen.getByText('Generating Report...')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /generating report/i })).toBeDisabled();
  });

  it('disables components when disabled prop is true', () => {
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
        disabled={true}
      />
    );

    const pdfButton = option(/Professional formatted report/);
    const exportButton = screen.getByText('Export as PDF');

    expect(pdfButton).toBeDisabled();
    expect(exportButton).toBeDisabled();
  });

  it('shows export tips', () => {
    render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(screen.getByText(text('PDF format is recommended for sharing and presentations.'))).toBeInTheDocument();
    expect(screen.getByText(text('Use Excel or CSV for further data analysis.'))).toBeInTheDocument();
  });

  it('updates export button text based on selected format', () => {
    const { rerender } = render(
      <ExportFormatSelector
        selectedFormat="pdf"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(screen.getByText('Export as PDF')).toBeInTheDocument();

    rerender(
      <ExportFormatSelector
        selectedFormat="csv"
        onFormatChange={mockOnFormatChange}
        onExport={mockOnExport}
        loading={false}
      />
    );

    expect(screen.getByText('Export as CSV')).toBeInTheDocument();
  });
});