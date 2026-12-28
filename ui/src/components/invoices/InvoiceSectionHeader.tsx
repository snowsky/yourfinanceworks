import { ReactNode } from "react";
import { LucideIcon } from "lucide-react";

interface InvoiceSectionHeaderProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  /** Sits next to the title, e.g. a help icon. */
  help?: ReactNode;
  /** Actions; they drop below the title when there is no room beside it. */
  children?: ReactNode;
}

export function InvoiceSectionHeader({ icon: Icon, title, description, help, children }: InvoiceSectionHeaderProps) {
  return (
    <div className="mb-8 flex flex-col gap-4 border-b border-border/50 pb-6 lg:flex-row lg:items-center lg:justify-between">
      <div className="flex min-w-0 items-center gap-4">
        <div className="shrink-0 rounded-xl bg-primary/10 p-3">
          <Icon className="h-6 w-6 text-primary" />
        </div>
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h2 className="text-2xl font-bold tracking-tight text-foreground">{title}</h2>
            {help}
          </div>
          {description && <p className="text-sm text-muted-foreground">{description}</p>}
        </div>
      </div>
      {children}
    </div>
  );
}
