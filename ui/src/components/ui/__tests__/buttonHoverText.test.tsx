import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Button } from '@/components/ui/button';
import { ProfessionalButton } from '@/components/ui/professional-button';

const ACCENT_TEXT = 'hover:text-accent-foreground';

describe.each([['Button', Button], ['ProfessionalButton', ProfessionalButton]] as const)('%s hover text', (_, Component) => {
  const classes = (variant: 'outline' | 'ghost', className?: string) => {
    render(<Component variant={variant} className={className}>Label</Component>);
    return screen.getByRole('button').className.split(/\s+/);
  };

  it.each(['outline', 'ghost'] as const)('matches the accent background by default (%s)', (variant) => {
    expect(classes(variant)).toEqual(expect.arrayContaining(['hover:bg-accent', ACCENT_TEXT]));
  });

  it.each(['outline', 'ghost'] as const)('stays its own colour on a custom background (%s)', (variant) => {
    const list = classes(variant, 'text-primary hover:bg-primary/10');
    expect(list).toEqual(expect.arrayContaining(['text-primary', 'hover:bg-primary/10']));
    expect(list).not.toContain(ACCENT_TEXT);
    expect(list).not.toContain('hover:bg-accent');
  });

  it('uses the hover text it is given', () => {
    expect(classes('ghost', 'hover:bg-destructive/10 hover:text-destructive')).toContain('hover:text-destructive');
  });

  it('is not affected by a parent hover background', () => {
    expect(classes('ghost', 'group-hover:bg-primary/10')).toContain(ACCENT_TEXT);
  });
});
