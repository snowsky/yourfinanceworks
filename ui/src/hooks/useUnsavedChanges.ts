import { useCallback, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useConfirm } from "@/components/ui/confirm-dialog";

/**
 * Asks before unsaved edits are lost. Covers closing or reloading the tab,
 * links inside the app, and `leave()` (-1 goes back a page). The browser's Back button is not
 * covered: React Router only offers that with a data router.
 * Render `unsavedDialog` once. `description` replaces the invoice wording.
 */
export function useUnsavedChanges(dirty: boolean, description?: string) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { confirm, confirmDialog } = useConfirm();

  const leave = useCallback(async (to: string | -1) => {
    const ok = !dirty || await confirm({
      title: t("invoices.unsaved_title"),
      description: description ?? t("invoices.unsaved_description"),
      confirmText: t("invoices.unsaved_leave"),
      cancelText: t("invoices.unsaved_stay"),
      destructive: true,
    });
    if (!ok) return;
    if (to === -1) navigate(-1);
    else navigate(to);
  }, [dirty, description, confirm, navigate, t]);

  useEffect(() => {
    if (!dirty) return;

    const onBeforeUnload = (e: BeforeUnloadEvent) => e.preventDefault();
    const onClick = (e: MouseEvent) => {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const link = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!link || (link.target && link.target !== "_self") || link.hasAttribute("download")) return;
      if (link.origin !== window.location.origin) return;
      if (link.pathname === window.location.pathname) return; // same page: the form stays mounted
      e.preventDefault();
      e.stopPropagation();
      leave(link.pathname + link.search + link.hash);
    };

    window.addEventListener("beforeunload", onBeforeUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("beforeunload", onBeforeUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [dirty, leave]);

  return { leave, unsavedDialog: confirmDialog };
}
