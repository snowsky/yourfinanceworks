import { describe, it, expect } from 'vitest';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, resolve } from 'node:path';
import en from './locales/en.json';

// Every t('key', { defaultValue: '...' }) call must have its key in en.json,
// so a missing translation never hides behind an inline fallback.
const SRC = resolve(__dirname, '..');
const CALL = /\bt\(\s*(['"])([A-Za-z0-9_.]+)\1\s*,\s*\{[^{}]*?defaultValue\s*:/gs;

const lookup = (key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], en);

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return name === '__tests__' || name === 'node_modules' ? [] : files(full);
    return /\.(ts|tsx)$/.test(name) && !/\.test\./.test(name) ? [full] : [];
  });
}

describe('inline defaultValue fallbacks', () => {
  it('only reference keys that exist in en.json', () => {
    const missing: string[] = [];
    for (const file of files(SRC)) {
      const source = readFileSync(file, 'utf8');
      for (const m of source.matchAll(CALL)) {
        if (typeof lookup(m[2]) !== 'string') missing.push(`${file.slice(SRC.length + 1)}: ${m[2]}`);
      }
    }
    expect(missing).toEqual([]);
  });
});

// t('key') with no fallback: a missing key would show its code name on screen.
const PLAIN_CALL = /(?<![\w.])t\(\s*(['"])([A-Za-z_]\w*(?:\.\w+)+)\1\s*[,)]\s*([^\n]{0,120})/g;
// Plugin screens read their own locale files through a namespace.
const NAMESPACED = /useTranslation\(\s*['"]/;
// Not opened from anywhere in the app, and its text was never written.
const UNUSED = ['components/notifications/ApprovalNotificationPreferences.tsx'];

describe('translation keys without a fallback', () => {
  it('all exist in en.json', () => {
    const missing: string[] = [];
    for (const file of files(SRC)) {
      const name = file.slice(SRC.length + 1);
      const source = readFileSync(file, 'utf8');
      if (NAMESPACED.test(source) || UNUSED.includes(name)) continue;
      for (const m of source.matchAll(PLAIN_CALL)) {
        const hasFallback = m[0].slice(0, m[0].length - m[3].length).trimEnd().endsWith(',') && /^['"`]|defaultValue/.test(m[3]);
        const exists = ['', '_one', '_other'].some((suffix) => typeof lookup(m[2] + suffix) === 'string');
        if (!exists && !hasFallback) missing.push(`${name}: ${m[2]}`);
      }
    }
    expect(missing).toEqual([]);
  });
});
