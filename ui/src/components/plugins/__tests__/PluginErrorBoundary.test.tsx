import React from 'react';
import { render, screen } from '@testing-library/react';
import { vi } from 'vitest';
import { PluginErrorBoundary, PluginMenuErrorBoundary } from '../PluginErrorBoundary';

// Mock component that throws an error
const ThrowError = ({ shouldThrow }: { shouldThrow: boolean }) => {
  if (shouldThrow) {
    throw new Error('Test error');
  }
  return <div>No error</div>;
};

describe('PluginErrorBoundary', () => {
  // Suppress console.error for these tests
  const originalError = console.error;
  beforeAll(() => {
    console.error = vi.fn();
  });

  afterAll(() => {
    console.error = originalError;
  });

  it('renders children when there is no error', () => {
    render(
      <PluginErrorBoundary name="Test Plugin">
        <ThrowError shouldThrow={false} />
      </PluginErrorBoundary>
    );

    expect(screen.getByText('No error')).toBeInTheDocument();
  });

  it('shows the unavailable card when a child throws', () => {
    render(
      <PluginErrorBoundary name="Test Plugin">
        <ThrowError shouldThrow={true} />
      </PluginErrorBoundary>
    );

    expect(screen.getByText('Test Plugin Module Unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Retry Loading/ })).toBeInTheDocument();
  });
});

describe('PluginMenuErrorBoundary', () => {
  const originalError = console.error;
  beforeAll(() => {
    console.error = vi.fn();
  });

  afterAll(() => {
    console.error = originalError;
  });

  it('renders children when there is no error', () => {
    render(
      <PluginMenuErrorBoundary pluginId="test-plugin" pluginName="Test Plugin">
        <div>Menu item content</div>
      </PluginMenuErrorBoundary>
    );

    expect(screen.getByText('Menu item content')).toBeInTheDocument();
  });

  it('renders nothing when the menu item throws, so the sidebar survives', () => {
    const { container } = render(
      <PluginMenuErrorBoundary pluginId="test-plugin" pluginName="Test Plugin">
        <ThrowError shouldThrow={true} />
      </PluginMenuErrorBoundary>
    );

    expect(container).toBeEmptyDOMElement();
  });
});
