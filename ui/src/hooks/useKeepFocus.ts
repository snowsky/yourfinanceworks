import { useCallback, useEffect, useRef } from 'react';

/**
 * Controls disabled while something runs lose keyboard focus, and it does not come back.
 * Call `remember` just before starting; once `busy` ends, focus goes back to where it
 * was, unless it has moved somewhere else. `restore` does the same on demand, for a
 * dialog that opened in between.
 */
export function useKeepFocus(busy: boolean) {
  const last = useRef<HTMLElement | null>(null);
  const remember = useCallback(() => { last.current = document.activeElement as HTMLElement | null; }, []);
  const restore = useCallback(() => last.current?.focus(), []);

  useEffect(() => {
    if (busy) return;
    const timer = setTimeout(() => {
      if (!document.activeElement || document.activeElement === document.body) restore();
    });
    return () => clearTimeout(timer);
  }, [busy, restore]);

  return { remember, restore };
}
