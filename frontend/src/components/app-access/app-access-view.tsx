"use client";

import {
  ChevronLeftIcon,
  ChevronRightIcon,
  CopyIcon,
  MessageCircleIcon,
  QrCodeIcon,
  SearchIcon,
  SmartphoneIcon,
  XIcon,
} from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { CodeQrDialog } from "@/components/app-access/code-qr-dialog";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow, TableSurface } from "@/components/ui/table";
import { useDebounced } from "@/hooks/use-debounced";
import {
  useAppAccessCounts,
  useAppAccessList,
  useCancelCode,
  useMakeCodes,
  useTurnOffApp,
  type AppAccessItem,
  type AppState,
} from "@/lib/app-access-queries";
import { codeMessage, dayOf, prettyCode } from "@/lib/app-code";
import { useMe } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { whatsappUrl } from "@/lib/whatsapp";

const PAGE_SIZE = 25;
const MAX_PICKED = 100; // the API makes at most this many codes at once

const STATES: Record<AppState, { label: string; className: string }> = {
  none: { label: "No code", className: "bg-muted text-muted-foreground" },
  code: { label: "Code ready", className: "bg-amber-500/15 text-amber-700 dark:text-amber-400" },
  using: { label: "Using the app", className: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-400" },
  off: { label: "Turned off", className: "bg-red-500/15 text-red-700 dark:text-red-400" },
};

const TABS = [
  { value: "all", label: "All" },
  ...(Object.keys(STATES) as AppState[]).map((value) => ({ value, label: STATES[value].label })),
] as const;

function Details({ item }: { item: AppAccessItem }) {
  if (item.code && item.code_expires_at) {
    return (
      <>
        <span className="font-mono text-sm font-medium tracking-wide text-foreground">{prettyCode(item.code)}</span>
        <span className="block">Works until {dayOf(item.code_expires_at, { year: false })}</span>
      </>
    );
  }
  if (item.state === "using" && item.joined_at) {
    return (
      <>
        <span className="block">Joined {dayOf(item.joined_at)}</span>
        {item.last_opened_at && <span className="block">Last opened {dayOf(item.last_opened_at)}</span>}
      </>
    );
  }
  return (
    <>
      {item.turned_off_at && <span className="block">Turned off {dayOf(item.turned_off_at)}</span>}
      {!item.can_make_code && (
        <span className="block">
          {item.membership_status === "expired" ? "Membership ended, renew it first" : "Needs a membership first"}
        </span>
      )}
    </>
  );
}

export function AppAccessView() {
  const gym = useMe().data?.gym.name ?? "gym";
  const [tab, setTab] = useState<(typeof TABS)[number]["value"]>("all");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [qr, setQr] = useState<{ name: string; code: string } | null>(null);
  const [cancelling, setCancelling] = useState<AppAccessItem | null>(null);
  const [turningOff, setTurningOff] = useState<AppAccessItem | null>(null);
  const q = useDebounced(search.trim(), 300) || undefined;

  const counts = useAppAccessCounts(q);
  const list = useAppAccessList({ q, state: tab === "all" ? undefined : tab, page, page_size: PAGE_SIZE });
  const make = useMakeCodes();
  const cancel = useCancelCode();
  const turnOff = useTurnOffApp();

  const items = list.data?.items ?? [];
  const total = list.data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // Rows can leave the last page when their state changes; step back rather than show nothing.
  if (list.data && !list.isPlaceholderData && page > pages) setPage(pages);

  const pickable = items.filter((i) => i.can_make_code).map((i) => i.member_id);
  const allPicked = pickable.length > 0 && pickable.every((id) => picked.has(id));
  const toggle = (ids: string[], on: boolean) => {
    const next = new Set(picked);
    for (const id of ids) next[on ? "add" : "delete"](id);
    if (next.size > MAX_PICKED) return void toast.warning(`Pick up to ${MAX_PICKED} members at a time`);
    setPicked(next);
  };

  return (
    <>
      <div className="-mx-1 flex gap-1 overflow-x-auto px-1 pb-1">
        {TABS.map((t) => (
          <button
            key={t.value}
            type="button"
            aria-pressed={tab === t.value}
            onClick={() => {
              setTab(t.value);
              setPage(1);
            }}
            className={cn(
              "flex shrink-0 items-center gap-1.5 rounded-full border px-3 py-1 text-sm transition-colors",
              tab === t.value ? "border-primary bg-primary text-primary-foreground" : "hover:bg-muted",
            )}
          >
            {t.label}
            {counts.data && (
              <span className={cn("tabular-nums", tab === t.value ? "opacity-80" : "text-muted-foreground")}>
                {counts.data[t.value]}
              </span>
            )}
          </button>
        ))}
      </div>

      <div className="relative">
        <SearchIcon className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          aria-label="Search members"
          placeholder="Search name, phone or email"
          className="pl-8"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
      </div>

      {picked.size > 0 && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border/70 bg-muted/40 px-4 py-2.5 text-sm">
          <span className="font-medium">{picked.size} selected</span>
          <Button
            size="sm"
            disabled={make.isPending}
            onClick={() => make.mutate([...picked], { onSuccess: () => setPicked(new Set()) })}
          >
            Make {picked.size === 1 ? "code" : "codes"}
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setPicked(new Set())}>
            Clear
          </Button>
        </div>
      )}

      {list.isPending ? (
        <Skeleton className="h-96 w-full rounded-xl" />
      ) : list.isError ? (
        <p className="text-sm text-destructive">{list.error.message}</p>
      ) : total === 0 ? (
        <Empty className="border">
          <EmptyHeader>
            <EmptyMedia variant="icon">
              <SmartphoneIcon />
            </EmptyMedia>
            <EmptyTitle>{q || tab !== "all" ? "No matching members" : "No members yet"}</EmptyTitle>
            <EmptyDescription>
              {q || tab !== "all"
                ? "Try a different search or filter."
                : "Add members first, then make their app codes here."}
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      ) : (
        <TableSurface className="rounded-2xl border-border/70">
          <Table className={cn(list.isPlaceholderData && "opacity-60")}>
            <TableHeader>
              <TableRow>
                <TableHead className="w-10 pl-4">
                  <Checkbox
                    aria-label="Select everyone on this page who can have a code"
                    disabled={pickable.length === 0}
                    checked={allPicked}
                    indeterminate={!allPicked && pickable.some((id) => picked.has(id))}
                    onCheckedChange={(on) => toggle(pickable, !!on)}
                  />
                </TableHead>
                <TableHead>Member</TableHead>
                <TableHead className="hidden sm:table-cell">App</TableHead>
                <TableHead className="hidden md:table-cell">Details</TableHead>
                <TableHead className="pr-4 text-right">
                  <span className="sr-only">Actions</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.map((item) => {
                const { code, code_expires_at: expires } = item;
                const badge = (
                  <span
                    className={cn(
                      "inline-flex rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap",
                      STATES[item.state].className,
                    )}
                  >
                    {STATES[item.state].label}
                  </span>
                );
                return (
                  <TableRow key={item.member_id}>
                    <TableCell className="pl-4">
                      {item.can_make_code && (
                        <Checkbox
                          aria-label={`Select ${item.name}`}
                          checked={picked.has(item.member_id)}
                          onCheckedChange={(on) => toggle([item.member_id], !!on)}
                        />
                      )}
                    </TableCell>
                    <TableCell className="whitespace-normal">
                      <Link href={`/members/${item.member_id}`} className="font-medium hover:underline">
                        {item.name}
                      </Link>
                      <span className="block text-xs text-muted-foreground tabular-nums">{item.phone}</span>
                      {/* On a phone the other columns fold in here. */}
                      <div className="mt-1.5 sm:hidden">{badge}</div>
                      <div className="mt-1 text-xs text-muted-foreground md:hidden">
                        <Details item={item} />
                      </div>
                    </TableCell>
                    <TableCell className="hidden sm:table-cell">{badge}</TableCell>
                    <TableCell className="hidden text-xs text-muted-foreground md:table-cell">
                      <Details item={item} />
                    </TableCell>
                    <TableCell className="pr-4">
                      <div className="flex flex-wrap justify-end gap-1">
                        {item.can_make_code && (
                          <Button
                            size="sm"
                            variant="outline"
                            disabled={make.isPending}
                            onClick={() =>
                              make.mutate([item.member_id], { onSuccess: () => toggle([item.member_id], false) })
                            }
                          >
                            {item.state === "off" ? "Make new code" : "Make code"}
                          </Button>
                        )}
                        {code && expires && (
                          <>
                            <Button
                              size="icon-sm"
                              variant="outline"
                              title="Send on WhatsApp"
                              aria-label={`Send ${item.name}'s code on WhatsApp`}
                              nativeButton={false}
                              render={
                                <a
                                  href={whatsappUrl(item.phone, codeMessage(item.name, gym, code, expires))}
                                  target="_blank"
                                  rel="noreferrer"
                                />
                              }
                            >
                              <MessageCircleIcon />
                            </Button>
                            <Button
                              size="icon-sm"
                              variant="outline"
                              title="Copy code"
                              aria-label={`Copy ${item.name}'s code`}
                              onClick={async () => {
                                try {
                                  await navigator.clipboard.writeText(prettyCode(code));
                                  toast.success("Code copied");
                                } catch {
                                  toast.error("Couldn't copy. Select the code and copy it by hand.");
                                }
                              }}
                            >
                              <CopyIcon />
                            </Button>
                            <Button
                              size="icon-sm"
                              variant="outline"
                              title="Show QR code"
                              aria-label={`Show ${item.name}'s QR code`}
                              onClick={() => setQr({ name: item.name, code })}
                            >
                              <QrCodeIcon />
                            </Button>
                            <Button
                              size="icon-sm"
                              variant="ghost"
                              title="Cancel code"
                              aria-label={`Cancel ${item.name}'s code`}
                              onClick={() => setCancelling(item)}
                            >
                              <XIcon />
                            </Button>
                          </>
                        )}
                        {item.state === "using" && (
                          <Button size="sm" variant="ghost" onClick={() => setTurningOff(item)}>
                            Turn off
                          </Button>
                        )}
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          <div className="flex items-center justify-between px-4 py-2 text-xs text-muted-foreground">
            <span>
              {total} member{total === 1 ? "" : "s"}
            </span>
            {pages > 1 && (
              <div className="flex items-center gap-1">
                <span className="mr-1">
                  Page {page} of {pages}
                </span>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Previous page"
                  disabled={page <= 1}
                  onClick={() => setPage(page - 1)}
                >
                  <ChevronLeftIcon />
                </Button>
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Next page"
                  disabled={page >= pages}
                  onClick={() => setPage(page + 1)}
                >
                  <ChevronRightIcon />
                </Button>
              </div>
            )}
          </div>
        </TableSurface>
      )}

      <CodeQrDialog member={qr} onClose={() => setQr(null)} />
      <ConfirmDialog
        open={cancelling !== null}
        onOpenChange={(open) => !open && setCancelling(null)}
        title="Cancel this code?"
        description={`${cancelling?.name}'s code will stop working. You can make a new one at any time.`}
        confirmLabel="Cancel code"
        pending={cancel.isPending}
        onConfirm={() =>
          cancelling && cancel.mutate(cancelling.member_id, { onSettled: () => setCancelling(null) })
        }
      />
      <ConfirmDialog
        open={turningOff !== null}
        onOpenChange={(open) => !open && setTurningOff(null)}
        title="Turn off app access?"
        description={`${turningOff?.name} will be locked out of the app until you make a new code. Their history is kept.`}
        confirmLabel="Turn off"
        pending={turnOff.isPending}
        onConfirm={() =>
          turningOff && turnOff.mutate(turningOff.member_id, { onSettled: () => setTurningOff(null) })
        }
      />
    </>
  );
}
