import { render, screen } from '@testing-library/react';
import postcss from 'postcss';
import tailwindcss from 'tailwindcss';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Command, CommandItem, CommandList } from '../command';

// jsdom applies no Tailwind styles by itself, so compile the ones on the page:
// an option can look right in a test and still ignore the mouse in a browser.
const applyStyles = async () => {
  const { css } = await postcss([
    tailwindcss({ content: [{ raw: document.body.innerHTML, extension: 'html' }], corePlugins: { preflight: false } }),
  ]).process('@tailwind utilities;', { from: undefined });
  const style = document.createElement('style');
  style.textContent = css;
  document.head.append(style);
};

describe('CommandItem', () => {
  afterEach(() => document.head.querySelectorAll('style').forEach((style) => style.remove()));

  it('takes mouse clicks unless it is disabled', async () => {
    render(
      <Command>
        <CommandList>
          <CommandItem onSelect={vi.fn()}>Open</CommandItem>
          <CommandItem disabled>Locked</CommandItem>
        </CommandList>
      </Command>,
    );
    await applyStyles();

    const open = getComputedStyle(screen.getByRole('option', { name: 'Open' }));
    const locked = getComputedStyle(screen.getByRole('option', { name: 'Locked' }));
    expect(locked.pointerEvents).toBe('none');
    expect(open.pointerEvents).not.toBe('none');
    expect(open.opacity).not.toBe('0.5');
  });
});
