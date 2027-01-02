import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Guards WCAG 1.4.3 (AA text, ≥4.5:1) for the core token pairs of every theme
 * defined in src/index.css. Themes cascade: `.dark`-based themes are layered on
 * top of `:root` + `.dark`, and the amber terminal composes with `.theme-terminal`.
 */
const css = readFileSync(path.resolve(__dirname, '../index.css'), 'utf8');

function readBlock(selector: string): Record<string, string> {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const match = css.match(new RegExp(`^\\s*${escaped}\\s*\\{([\\s\\S]*?)^\\s*\\}`, 'm'));
  if (!match) throw new Error(`Theme block ${selector} not found in index.css`);
  const vars: Record<string, string> = {};
  for (const [, name, value] of match[1].matchAll(/--([\w-]+):\s*([\d.]+ [\d.]+% [\d.]+%)/g)) {
    vars[name] = value;
  }
  return vars;
}

const THEMES: Record<string, string[]> = {
  ':root': [':root'],
  '.dark': [':root', '.dark'],
  '.theme-premium-dark': [':root', '.dark', '.theme-premium-dark'],
  '.theme-terminal': [':root', '.dark', '.theme-terminal'],
  '.theme-terminal-amber': [':root', '.dark', '.theme-terminal', '.theme-terminal-amber'],
  '.theme-sepia': [':root', '.theme-sepia'],
};

const PAIRS: Array<[string, string]> = [
  ['muted-foreground', 'background'],
  ['muted-foreground', 'muted'],
  ['muted-foreground', 'card'],
  ['primary-foreground', 'primary'],
  ['destructive-foreground', 'destructive'],
  ['foreground', 'background'],
  ['primary-text', 'background'],
  ['primary-text', 'card'],
  ['primary-text', 'muted'],
  ['destructive-text', 'background'],
  ['destructive-text', 'card'],
  ['destructive-text', 'muted'],
  ['warning-text', 'background'],
  ['warning-text', 'card'],
  ['warning-text', 'muted'],
  ['success-text', 'background'],
  ['success-text', 'card'],
  ['success-text', 'muted'],
  ['outflow-text', 'background'],
  ['outflow-text', 'card'],
  ['outflow-text', 'muted'],
  ['info-text', 'background'],
  ['info-text', 'card'],
  ['info-text', 'muted'],
];

function hslToRgb(h: number, s: number, l: number): [number, number, number] {
  const a = s * Math.min(l, 1 - l);
  const f = (n: number) => {
    const k = (n + h / 30) % 12;
    return l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1));
  };
  return [f(0), f(8), f(4)];
}

function luminance(token: string): number {
  const [h, s, l] = token.split(' ').map((part) => parseFloat(part));
  const linear = hslToRgb(h, s / 100, l / 100).map((c) =>
    c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function ratio(a: number, b: number): number {
  const [hi, lo] = [a, b].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function contrast(a: string, b: string): number {
  return ratio(luminance(a), luminance(b));
}

/** Contrast of `text` on a 10% tint of `fill` over `surface`: the status chip recipe. */
function contrastOnTint(text: string, fill: string, surface: string): number {
  const rgb = (token: string) => {
    const [h, s, l] = token.split(' ').map((part) => parseFloat(part));
    return hslToRgb(h, s / 100, l / 100);
  };
  const [over, under] = [rgb(fill), rgb(surface)];
  const linear = over.map((c, i) => {
    const mixed = c * 0.1 + under[i] * 0.9;
    return mixed <= 0.03928 ? mixed / 12.92 : ((mixed + 0.055) / 1.055) ** 2.4;
  });
  return ratio(luminance(text), 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]);
}

describe('theme token contrast (WCAG AA 4.5:1)', () => {
  for (const [theme, layers] of Object.entries(THEMES)) {
    const tokens = Object.assign({}, ...layers.map(readBlock)) as Record<string, string>;

    for (const [fg, bg] of PAIRS) {
      it(`${theme}: ${fg} on ${bg}`, () => {
        expect(tokens[fg], `--${fg} missing`).toBeDefined();
        expect(tokens[bg], `--${bg} missing`).toBeDefined();
        expect(contrast(tokens[fg], tokens[bg])).toBeGreaterThanOrEqual(4.5);
      });
    }
  }

  for (const [theme, layers] of Object.entries(THEMES)) {
    const tokens = Object.assign({}, ...layers.map(readBlock)) as Record<string, string>;
    for (const fill of ['primary', 'success', 'warning', 'destructive', 'outflow', 'info']) {
      it(`${theme}: ${fill} chip text on its own tint`, () => {
        expect(contrastOnTint(tokens[`${fill}-text`], tokens[fill], tokens.card)).toBeGreaterThanOrEqual(4.5);
      });
    }
  }

  it('computes known reference ratios', () => {
    expect(contrast('0 0% 0%', '0 0% 100%')).toBeCloseTo(21, 5);
    expect(contrast('0 0% 100%', '0 72% 60%')).toBeCloseTo(3.82, 2);
  });
});
