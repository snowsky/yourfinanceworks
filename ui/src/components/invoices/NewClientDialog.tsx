import { useTranslation } from "react-i18next";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CurrencySelector } from "@/components/ui/currency-selector";

export interface NewClientForm {
  name: string;
  email: string;
  phone: string;
  address: string;
  preferred_currency: string;
}

interface NewClientDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  form: NewClientForm;
  onFormChange: (form: NewClientForm) => void;
  defaultCurrency?: string;
  onCreate: () => Promise<unknown>;
}

export function NewClientDialog({ open, onOpenChange, form, onFormChange, defaultCurrency, onCreate }: NewClientDialogProps) {
  const { t } = useTranslation();

  const field = (name: "name" | "email" | "phone" | "address", type = "text") => (
    <div className="space-y-2">
      <Label htmlFor={`new-client-${name}`}>{t(`invoices.${name}`)}</Label>
      <Input
        id={`new-client-${name}`}
        type={type}
        value={form[name] || ""}
        onChange={(e) => onFormChange({ ...form, [name]: e.target.value })}
      />
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{t("invoices.add_new_client")}</DialogTitle>
        </DialogHeader>
        <div className="space-y-4 py-2">
          {field("name")}
          {field("email", "email")}
          {field("phone", "tel")}
          {field("address")}
          <div className="space-y-2">
            <Label htmlFor="new-client-currency">{t("invoices.preferred_currency")}</Label>
            <CurrencySelector
              id="new-client-currency"
              value={form.preferred_currency || defaultCurrency || "USD"}
              onValueChange={(value) => onFormChange({ ...form, preferred_currency: value })}
              placeholder={t("invoices.select_preferred_currency")}
            />
          </div>
        </div>
        <DialogFooter className="gap-2 sm:gap-0">
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            {t("invoices.cancel")}
          </Button>
          {/* The hook has already shown the reason when creating fails. */}
          <Button type="button" onClick={() => { onCreate().catch(() => undefined); }}>
            {t("invoices.add_client")}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
