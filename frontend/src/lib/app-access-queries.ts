"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api, unwrap, type Schemas } from "@/lib/api/client";

export type AppAccessItem = Schemas["AppAccessItem"];
export type AppState = AppAccessItem["state"];
export type AppAccessFilters = { q?: string; state?: AppState; page?: number; page_size?: number };

const all = ["app-access"] as const;

function onError(error: Error) {
  toast.error(error.message);
}

export function useAppAccessList(filters: AppAccessFilters) {
  return useQuery({
    queryKey: [...all, "list", filters],
    queryFn: () => unwrap(api.GET("/api/app-access", { params: { query: filters } })),
    placeholderData: keepPreviousData,
  });
}

export function useAppAccessCounts(q?: string) {
  return useQuery({
    queryKey: [...all, "counts", q],
    queryFn: () => unwrap(api.GET("/api/app-access/counts", { params: { query: { q } } })),
    placeholderData: keepPreviousData,
  });
}

const SKIP_REASONS: Record<Schemas["SkippedMember"]["reason"], string> = {
  using: "already using the app",
  has_code: "already has a code",
  no_membership: "needs a membership first",
};

const people = (n: number) => `${n} member${n === 1 ? "" : "s"}`;

/** Makes a code each for one or more members, and says who was left out and why. */
export function useMakeCodes() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (member_ids: string[]) => unwrap(api.POST("/api/app-access/codes", { body: { member_ids } })),
    onSuccess: ({ made, skipped }) => {
      const description =
        skipped.length === 0
          ? undefined
          : skipped.length <= 3
            ? skipped.map((s) => `${s.name}: ${SKIP_REASONS[s.reason]}`).join(". ")
            : (Object.keys(SKIP_REASONS) as (keyof typeof SKIP_REASONS)[])
                .map((r) => [skipped.filter((s) => s.reason === r).length, SKIP_REASONS[r]] as const)
                .filter(([n]) => n > 0)
                .map(([n, why]) => `${n} ${why}`)
                .join(", ");
      if (made > 0) toast.success(made === 1 ? "Code ready" : `Codes ready for ${people(made)}`, { description });
      else toast.warning("No new codes made", { description });
    },
    onError,
    onSettled: () => qc.invalidateQueries({ queryKey: all }),
  });
}

export function useCancelCode() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (memberId: string) =>
      unwrap(api.DELETE("/api/app-access/{member_id}/code", { params: { path: { member_id: memberId } } })),
    onSuccess: () => toast.success("Code cancelled"),
    onError,
    onSettled: () => qc.invalidateQueries({ queryKey: all }),
  });
}

export function useTurnOffApp() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (memberId: string) =>
      unwrap(api.DELETE("/api/app-access/{member_id}", { params: { path: { member_id: memberId } } })),
    onSuccess: () => toast.success("App access turned off"),
    onError,
    onSettled: () => qc.invalidateQueries({ queryKey: all }),
  });
}
