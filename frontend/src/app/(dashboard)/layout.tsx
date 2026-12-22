"use client";

import type { ReactNode } from "react";
import { usePathname } from "next/navigation";

import { DashboardAuthGuard } from "@/features/authentication/components/DashboardAuthGuard";
import { DashboardSidebar } from "@/shared/components/layout/DashboardSidebar";
import { MobileTabBar } from "@/shared/components/layout/MobileTabBar";
import { cn } from "@/shared/lib/utils";

export default function DashboardLayout({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const isWorkspace =
    pathname.startsWith("/trip-planner") ||
    pathname.startsWith("/navigation") ||
    pathname.startsWith("/chat");

  return (
    <DashboardAuthGuard>
      <div
        className={cn(
          "flex bg-ink-50 dark:bg-ink-900",
          isWorkspace ? "h-[100dvh] overflow-hidden" : "min-h-screen"
        )}
      >
        <DashboardSidebar />
        <main
          className={cn(
            "flex-1",
            isWorkspace ? "h-full overflow-hidden pb-16 lg:pb-0" : "overflow-y-auto pb-20 lg:pb-0"
          )}
        >
          {children}
        </main>
        <MobileTabBar />
      </div>
    </DashboardAuthGuard>
  );
}
