"use client";

import { AppAccessView } from "@/components/app-access/app-access-view";
import { PageHeader } from "@/components/page-header";
import { useCan, useMe } from "@/lib/queries";

export default function AppAccessPage() {
  const me = useMe();
  const can = useCan();
  if (!me.data) return null;
  if (!can.has("members_view")) {
    return <p className="text-sm text-muted-foreground">App access is handled by the front desk.</p>;
  }
  if (!me.data.gym.app_enabled) {
    return <p className="text-sm text-muted-foreground">Your gym&apos;s app isn&apos;t set up yet.</p>;
  }
  return (
    <>
      <PageHeader
        title="App access"
        description="Each member needs their own code to use the app. A code works once, for 7 days."
      />
      <AppAccessView />
    </>
  );
}
