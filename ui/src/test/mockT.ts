import en from '@/i18n/locales/en.json';

// A stand-in for i18next's `t` in unit tests: resolves the key from the real
// en.json (with {{interpolation}} and _one/_other plurals), then `defaultValue`, then the key itself.
export function mockT(key: string, opts?: Record<string, unknown>): string {
  const lookup = (path: string) => path
    .split('.')
    .reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], en);
  const plural = typeof opts?.count === 'number' ? lookup(`${key}_${opts.count === 1 ? 'one' : 'other'}`) : undefined;
  const found = plural ?? lookup(key);
  let s = typeof found === 'string' ? found : typeof opts?.defaultValue === 'string' ? opts.defaultValue : key;
  if (opts) {
    for (const [k, v] of Object.entries(opts)) {
      if (k !== 'defaultValue') s = s.split(`{{${k}}}`).join(String(v));
    }
  }
  return s;
}
