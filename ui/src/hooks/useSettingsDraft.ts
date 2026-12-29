import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from "react";

type ReportUnsaved = (id: string, section: string, unsaved: boolean) => void;

/** Tells a settings form which section it is in and where to report unsaved edits. */
export const SettingsSectionContext = createContext<{ section: string; reportUnsaved: ReportUnsaved } | null>(null);

/** Collects the sections that have unsaved edits. For the page that hosts the forms. */
export function useUnsavedSections() {
  const [forms, setForms] = useState<Record<string, string>>({});
  const reportUnsaved = useCallback<ReportUnsaved>((id, section, unsaved) => {
    setForms((prev) => {
      if (unsaved === (id in prev)) return prev;
      const { [id]: _removed, ...rest } = prev;
      return unsaved ? { ...rest, [id]: section } : rest;
    });
  }, []);
  const unsavedSections = useMemo(() => [...new Set(Object.values(forms))], [forms]);
  return { unsavedSections, reportUnsaved };
}

/** Reports whether this form has unsaved edits. Does nothing outside the Settings page. */
export function useReportUnsaved(unsaved: boolean) {
  const id = useId();
  const context = useContext(SettingsSectionContext);
  const section = context?.section;
  const reportUnsaved = context?.reportUnsaved;
  useEffect(() => {
    if (section === undefined || !reportUnsaved) return;
    reportUnsaved(id, section, unsaved);
    return () => reportUnsaved(id, section, false);
  }, [id, section, reportUnsaved, unsaved]);
}

/**
 * Tracks a settings form against its last saved values, so that a refetch (every save on the
 * page triggers some) never replaces what the user is typing.
 *
 * - `load(values, apply)`: call when server data arrives. Runs `apply` unless there are unsaved edits.
 * - `markSaved(values)`: call with the values that were submitted, not the current ones, so edits
 *   made while the save was running still count as unsaved.
 *
 * `draft` and `values` must have the same shape.
 */
export function useSettingsDraft<T>(draft: T) {
  const current = JSON.stringify(draft);
  const [saved, setSaved] = useState<string | null>(null);
  const unsaved = saved !== null && saved !== current;
  const unsavedRef = useRef(unsaved);
  unsavedRef.current = unsaved;
  useReportUnsaved(unsaved);

  const markSaved = useCallback((values: T) => setSaved(JSON.stringify(values)), []);
  const load = useCallback((values: T, apply: (values: T) => void) => {
    if (unsavedRef.current) return;
    setSaved(JSON.stringify(values));
    apply(values);
  }, []);

  return { load, markSaved };
}
