import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MetricCard } from '../professional-card';

describe('MetricCard change color', () => {
  it('shows an increase as bad when the tone says so', () => {
    render(<MetricCard title="Overdue" value="3" tone="overdue" change={{ value: 20, type: 'increase', tone: 'bad' }} />);
    expect(screen.getByText(/20%/).className).toContain('text-destructive');
  });

  it('defaults to increase = good and decrease = bad', () => {
    render(<>
      <MetricCard title="Up" value="1" change={{ value: 5, type: 'increase' }} />
      <MetricCard title="Down" value="1" change={{ value: 6, type: 'decrease' }} />
    </>);
    expect(screen.getByText(/5%/).className).toContain('text-success');
    expect(screen.getByText(/6%/).className).toContain('text-destructive');
  });

  it('does not color a change of zero', () => {
    render(<MetricCard title="Flat" value="0" change={{ value: 0, type: 'increase' }} />);
    expect(screen.getByText(/0%/).className).toContain('text-muted-foreground');
  });
});
