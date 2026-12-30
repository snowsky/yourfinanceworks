import * as React from "react"
import { ChevronUp, ChevronDown, ChevronsUpDown } from "lucide-react"

import { cn } from "@/lib/utils"
import { useListDensity } from "@/hooks/use-list-density"

const Table = React.forwardRef<
  HTMLTableElement,
  React.HTMLAttributes<HTMLTableElement>
>(({ className, ...props }, ref) => (
  <div className="relative w-full overflow-auto rounded-xl [container-type:inline-size]">
    <table
      ref={ref}
      className={cn(
        "w-full caption-bottom text-sm [border-collapse:separate] [border-spacing:0]",
        className
      )}
      {...props}
    />
  </div>
))
Table.displayName = "Table"

const TableHeader = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <thead
    ref={ref}
    className={cn(
      "[&_tr]:border-b [&_tr]:border-border/60",
      className
    )}
    {...props}
  />
))
TableHeader.displayName = "TableHeader"

const TableBody = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <tbody
    ref={ref}
    className={cn(
      "[&_tr:last-child]:border-0 [&_tr:nth-child(even)]:bg-muted/[0.18]",
      className
    )}
    {...props}
  />
))
TableBody.displayName = "TableBody"

const TableFooter = React.forwardRef<
  HTMLTableSectionElement,
  React.HTMLAttributes<HTMLTableSectionElement>
>(({ className, ...props }, ref) => (
  <tfoot
    ref={ref}
    className={cn(
      "border-t bg-muted/50 font-medium [&>tr]:last:border-b-0",
      className
    )}
    {...props}
  />
))
TableFooter.displayName = "TableFooter"

const TableRow = React.forwardRef<
  HTMLTableRowElement,
  React.HTMLAttributes<HTMLTableRowElement>
>(({ className, ...props }, ref) => (
  <tr
    ref={ref}
    className={cn(
      "border-b border-border/50 transition-colors hover:bg-muted/55 data-[state=selected]:bg-primary/10",
      className
    )}
    {...props}
  />
))
TableRow.displayName = "TableRow"

interface TableHeadProps extends React.ThHTMLAttributes<HTMLTableCellElement> {
  sortable?: boolean;
  sortDirection?: "asc" | "desc" | null;
  onSort?: () => void;
}

const TableHead = React.forwardRef<HTMLTableCellElement, TableHeadProps>(
  ({ className, sortable, sortDirection, onSort, children, ...props }, ref) => {
    const { density } = useListDensity();
    const densityClass = density === "compact" ? "h-10 px-3 text-[11px]" : "h-12 px-4 text-xs";

    const SortIcon = sortDirection === "asc"
      ? ChevronUp
      : sortDirection === "desc"
        ? ChevronDown
        : ChevronsUpDown;

    return (
      <th
        ref={ref}
        className={cn(
          "sticky top-0 z-10 text-left align-middle font-semibold uppercase tracking-wide text-muted-foreground bg-muted/80 backdrop-blur-sm [&:has([role=checkbox])]:pr-0",
          densityClass,
          className
        )}
        aria-sort={sortable ? (sortDirection === "asc" ? "ascending" : sortDirection === "desc" ? "descending" : "none") : undefined}
        {...props}
      >
        {sortable ? (
          <button
            type="button"
            onClick={onSort}
            className="-mx-1 inline-flex min-h-8 items-center gap-1 rounded px-1 font-[inherit] uppercase tracking-[inherit] transition-colors hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {children}
            <SortIcon className={cn(
              "h-3.5 w-3.5 shrink-0",
              sortDirection ? "text-foreground" : "text-muted-foreground"
            )} aria-hidden="true" />
          </button>
        ) : children}
      </th>
    );
  }
)
TableHead.displayName = "TableHead"

const TableCell = React.forwardRef<
  HTMLTableCellElement,
  React.TdHTMLAttributes<HTMLTableCellElement>
>(({ className, ...props }, ref) => {
  const { density } = useListDensity();
  const densityClass = density === "compact" ? "px-3 py-2.5" : "px-4 py-3.5";
  return (
    <td
      ref={ref}
      className={cn(
        "align-middle [&:has([role=checkbox])]:pr-0",
        densityClass,
        className
      )}
      {...props}
    />
  )
})
TableCell.displayName = "TableCell"

const TableCaption = React.forwardRef<
  HTMLTableCaptionElement,
  React.HTMLAttributes<HTMLTableCaptionElement>
>(({ className, ...props }, ref) => (
  <caption
    ref={ref}
    className={cn("mt-4 text-sm text-muted-foreground", className)}
    {...props}
  />
))
TableCaption.displayName = "TableCaption"

/**
 * Empty-state block for a full-width table row. It stays centred in the
 * visible part of the table even when the columns scroll sideways: the Table
 * wrapper is a size container, so 100cqw is the visible width.
 */
const TableEmptyState = ({
  icon,
  title,
  description,
  className,
}: {
  icon?: React.ReactNode
  title: React.ReactNode
  description?: React.ReactNode
  className?: string
}) => (
  <div
    className={cn(
      "sticky left-0 m-4 w-[calc(100cqw-2rem)] rounded-xl border-2 border-dashed border-muted-foreground/20 bg-muted/5 px-4 py-16 text-center",
      className
    )}
  >
    {icon && (
      <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-full bg-primary/10 text-primary [&_svg]:h-8 [&_svg]:w-8">
        {icon}
      </div>
    )}
    <h3 className="mb-2 text-xl font-bold">{title}</h3>
    {description && <p className="mx-auto max-w-sm text-muted-foreground">{description}</p>}
  </div>
)

export {
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableCaption,
  TableEmptyState,
}
