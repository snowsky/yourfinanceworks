import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { UploadModal } from './UploadModal';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string, options?: { defaultValue?: string; name?: string }) => options?.defaultValue?.replace('{{name}}', options.name || '') || key }) }));

describe('statement upload accessibility', () => {
  it('names upload controls and lets users remove a specific file', () => {
    const remove = vi.fn();
    render(<UploadModal open onClose={vi.fn()} files={[new File([''], 'march.pdf')]} onAddFiles={vi.fn()} onRemoveFile={remove} selectedProvider="auto" setSelectedProvider={vi.fn()} cardType="auto" setCardType={vi.fn()} dragActive={false} setDragActive={vi.fn()} loading={false} onUpload={vi.fn()} />);
    expect(screen.getByRole('combobox', { name: 'statements.select_provider' })).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'statements.card_type.label' })).toBeInTheDocument();
    expect(screen.getByLabelText('statements.select_files')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Remove march.pdf' }));
    expect(remove).toHaveBeenCalledWith(0);
  });
});
