import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import { PluginAuth } from '../PluginAuth';

describe('PluginAuth', () => {
  it('renders the sign-in form for a public plugin', () => {
    render(
      <MemoryRouter>
        <PluginAuth pluginId="time-tracking" tenantId="1" onAuthenticated={vi.fn()} />
      </MemoryRouter>,
    );

    expect(document.querySelector('input[type="password"]')).toBeInTheDocument();
    expect(screen.getAllByRole('button').length).toBeGreaterThan(0);
  });
});
