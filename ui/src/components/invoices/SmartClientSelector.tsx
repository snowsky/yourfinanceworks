import { forwardRef, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Check, ChevronsUpDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Command, CommandGroup, CommandInput, CommandItem, CommandList } from "@/components/ui/command";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Badge } from "@/components/ui/badge";
import { useDebounce } from "@/hooks/use-debounce";
import { cn } from "@/lib/utils";
import { Client, clientApi } from "@/lib/api";
import { formatTotals } from "@/lib/currency-totals";

// Amounts stay in their own currency; the scalar balance sums across currencies.
const outstandingLabel = (client: Client) =>
  formatTotals(client.outstanding_by_currency ?? { [client.preferred_currency || "USD"]: client.balance });

const SEARCH_LIMIT = 50;

const matches = (client: Client, needle: string) =>
  [client.name, client.email, client.phone].some((text) => text?.toLowerCase().includes(needle));

interface SmartClientSelectorProps {
  /** The clients already loaded; searching also asks the server for the rest. */
  clients: Client[];
  value: string;
  onValueChange: (value: string, client: Client) => void;
  placeholder?: string;
  disabled?: boolean;
  /** Set by FormControl, so the label and error message reach the button. */
  id?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean;
}

export const SmartClientSelector = forwardRef<HTMLButtonElement, SmartClientSelectorProps>(function SmartClientSelector({
  clients,
  value,
  onValueChange,
  placeholder,
  disabled = false,
  ...fieldProps
}, ref) {
  const { t } = useTranslation();

  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<Client>();

  const needle = search.trim().toLowerCase();
  const settled = useDebounce(needle, 300);
  const found = useQuery({
    queryKey: ["client-picker", "search", settled],
    queryFn: () => clientApi.getClients(0, SEARCH_LIMIT, undefined, settled),
    enabled: open && !!settled,
  });
  const searching = !!needle && (needle !== settled || found.isFetching);

  // The chosen client may not be among the loaded ones.
  const known = [...clients, ...(picked ? [picked] : [])].find((client) => client.id.toString() === value);
  const saved = useQuery({
    queryKey: ["client-picker", "client", value],
    queryFn: () => clientApi.getClient(Number(value)),
    enabled: !!value && !known,
  });
  const selectedClient = known ?? (value ? saved.data : undefined);

  // Clients who owe money first, then by name.
  const sortedClients = useMemo(() => {
    const listed = new Map(clients.map((client) => [client.id, client]));
    if (needle) {
      listed.forEach((client, id) => { if (!matches(client, needle)) listed.delete(id); });
      if (needle === settled) found.data?.items.forEach((client) => listed.set(client.id, client));
    }
    return [...listed.values()].sort((a, b) =>
      Number(b.balance > 0) - Number(a.balance > 0) || a.name.localeCompare(b.name));
  }, [clients, needle, settled, found.data]);

  const owingClients = sortedClients.filter((client) => client.balance > 0).slice(0, 3);
  const otherClients = sortedClients.filter((client) => !owingClients.includes(client));

  const changeOpen = (next: boolean) => {
    setOpen(next);
    if (!next) setSearch("");
  };

  const renderClient = (client: Client) => (
    <CommandItem
      key={client.id}
      value={client.id.toString()}
      onSelect={() => {
        setPicked(client);
        onValueChange(client.id.toString(), client);
        changeOpen(false);
      }}
      className="group flex items-center justify-between gap-3 cursor-pointer"
    >
      <div className="flex min-w-0 items-center space-x-2">
        <Check className={cn("h-4 w-4 shrink-0", value === client.id.toString() ? "opacity-100" : "opacity-0")} />
        <div className="min-w-0">
          <p className="truncate font-medium">{client.name}</p>
          <p className="truncate text-xs opacity-75 group-aria-selected:opacity-100">{client.email}</p>
        </div>
      </div>
      {client.balance > 0 && (
        <Badge variant="destructive" className="shrink-0 whitespace-nowrap text-xs">
          {outstandingLabel(client)}
        </Badge>
      )}
    </CommandItem>
  );

  const status = searching
    ? t("clients.picker.searching")
    : needle && found.isError
      ? t("clients.picker.search_failed")
      : sortedClients.length === 0
        ? t("clients.no_clients")
        : null;

  return (
    <Popover open={open} onOpenChange={changeOpen}>
      <PopoverTrigger asChild>
        <Button
          ref={ref}
          {...fieldProps}
          type="button"
          variant="outline"
          role="combobox"
          aria-expanded={open}
          // A field, not an action: it keeps its background on hover like the inputs beside it.
          className={cn("w-full justify-between hover:bg-background hover:text-foreground", fieldProps["aria-invalid"] && "border-destructive", disabled && "opacity-50 cursor-not-allowed")}
          disabled={disabled}
        >
          {selectedClient ? (
            <div className="flex min-w-0 items-center space-x-2">
              <span className="truncate">{selectedClient.name}</span>
              {selectedClient.balance > 0 && (
                <Badge variant="secondary" className="shrink-0 text-xs">
                  {t("clients.picker.due", { amount: outstandingLabel(selectedClient) })}
                </Badge>
              )}
            </div>
          ) : (
            placeholder ?? t("invoices.select_a_client")
          )}
          <ChevronsUpDown className="ml-2 h-4 w-4 shrink-0 opacity-50" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-[var(--radix-popover-trigger-width)] min-w-[16rem] p-0" align="start">
        {/* Filtering is done above, because the server finds clients that are not loaded. */}
        <Command shouldFilter={false}>
          <CommandInput value={search} onValueChange={setSearch} placeholder={t("clients.search_placeholder")} />
          <CommandList>
            {owingClients.length > 0 && (
              <CommandGroup heading={t("clients.picker.owing")}>{owingClients.map(renderClient)}</CommandGroup>
            )}
            {otherClients.length > 0 && (
              <CommandGroup heading={owingClients.length > 0 ? t("clients.picker.others") : t("clients.picker.all")}>
                {otherClients.map(renderClient)}
              </CommandGroup>
            )}
          </CommandList>
          {status && (
            <p role="status" className="px-3 py-3 text-center text-sm text-muted-foreground">{status}</p>
          )}
        </Command>
      </PopoverContent>
    </Popover>
  );
});
