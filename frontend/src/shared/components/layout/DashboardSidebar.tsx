"use client";

import {
  LayoutDashboard,
  MapPinned,
  MessageCircle,
  User,
  LogOut,
  Compass,
  Brain,
  Navigation,
  Camera,
  Bot,
  BookOpen,
  BarChart3,
  Cpu,
  PanelLeftClose,
  PanelLeftOpen,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { useCurrentUser, useLogout } from "@/features/authentication/hooks/useAuth";
import { cn } from "@/shared/lib/utils";

interface NavGroup {
  label: string;
  items: { href: string; label: string; icon: React.ElementType }[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: "Plan",
    items: [
      { href: "/home", label: "Dashboard", icon: LayoutDashboard },
      { href: "/trip-planner", label: "AI Planner", icon: Compass },
      { href: "/navigation", label: "Navigation", icon: Navigation },
    ],
  },
  {
    label: "Explore",
    items: [
      { href: "/tour-guide", label: "Travel Guide", icon: Bot },
      { href: "/explore", label: "Explore", icon: Camera },
      { href: "/chat", label: "AI Chat", icon: MessageCircle },
    ],
  },
  {
    label: "My Trips",
    items: [
      { href: "/saved-trips", label: "Trips", icon: MapPinned },
      { href: "/diary", label: "Diary", icon: BookOpen },
      { href: "/analytics", label: "Analytics", icon: BarChart3 },
    ],
  },
  {
    label: "Intelligence",
    items: [
      { href: "/memory", label: "Cognitive Memory", icon: Brain },
      { href: "/profile", label: "Profile", icon: User },
    ],
  },
];

export function DashboardSidebar() {
  const pathname = usePathname();
  const { data: user } = useCurrentUser();
  const logout = useLogout();
  const isPlannerWorkspace = pathname.startsWith("/trip-planner");
  const [collapsed, setCollapsed] = useState(isPlannerWorkspace);

  useEffect(() => {
    setCollapsed(isPlannerWorkspace);
  }, [isPlannerWorkspace]);

  return (
    <aside
      className={cn(
        "hidden shrink-0 flex-col border-r border-ink-100 bg-white py-4 transition-all duration-200 dark:border-ink-700 dark:bg-ink-900 lg:flex",
        collapsed ? "w-[72px] px-2" : "w-60 px-3"
      )}
    >
      {/* Logo + collapse toggle */}
      <div
        className={cn(
          "mb-5 flex items-center",
          collapsed ? "flex-col gap-2" : "justify-between px-1.5"
        )}
      >
        <Link
          href="/home"
          className="flex items-center gap-2"
          aria-label="SmartTrip AI home"
          title="SmartTrip AI"
        >
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-brand-600 text-white shadow-sm">
            <Cpu className="h-4 w-4" />
          </div>
          {!collapsed && (
            <span className="font-display text-base font-semibold text-ink-900 dark:text-white whitespace-nowrap">
              SmartTrip AI
            </span>
          )}
        </Link>

        <button
          type="button"
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? "Expand navigation sidebar" : "Collapse navigation sidebar"}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="rounded-lg p-1.5 text-ink-400 hover:bg-ink-50 hover:text-ink-700 dark:hover:bg-ink-800 dark:hover:text-ink-200"
        >
          {collapsed ? (
            <PanelLeftOpen className="h-4 w-4" />
          ) : (
            <PanelLeftClose className="h-4 w-4" />
          )}
        </button>
      </div>

      {/* Navigation groups */}
      <nav className="flex flex-1 flex-col gap-4 overflow-y-auto" aria-label="Main navigation">
        {NAV_GROUPS.map((group) => (
          <div key={group.label}>
            {!collapsed && (
              <p className="mb-1.5 px-2 text-[10px] font-semibold uppercase tracking-wider text-ink-400 dark:text-ink-600">
                {group.label}
              </p>
            )}
            <div className="flex flex-col gap-0.5">
              {group.items.map((item) => {
                const isActive = pathname.startsWith(item.href);
                const Icon = item.icon;
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    title={item.label}
                    className={cn(
                      "flex items-center rounded-xl text-sm font-medium transition-colors",
                      collapsed
                        ? "flex-col justify-center gap-0.5 px-1 py-2 text-[10px]"
                        : "gap-3 px-3 py-2",
                      isActive
                        ? "bg-brand-50 text-brand-700 dark:bg-brand-900/30 dark:text-brand-300"
                        : "text-ink-600 hover:bg-ink-50 dark:text-ink-300 dark:hover:bg-ink-800"
                    )}
                    aria-current={isActive ? "page" : undefined}
                  >
                    <Icon
                      className={cn(
                        "h-4 w-4 shrink-0",
                        isActive
                          ? "text-brand-600 dark:text-brand-400"
                          : "text-ink-400 dark:text-ink-500"
                      )}
                      aria-hidden="true"
                    />
                    <span className={cn(collapsed ? "truncate max-w-[60px] text-center leading-tight" : "")}>
                      {collapsed ? item.label.replace("Cognitive ", "").replace("Travel ", "") : item.label}
                    </span>
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* User footer */}
      <div
        className={cn(
          "mt-3 flex items-center rounded-xl border border-ink-100 dark:border-ink-700",
          collapsed ? "flex-col gap-2 p-2" : "gap-3 px-3 py-2.5"
        )}
      >
        <div
          className="flex h-8 w-8 items-center justify-center rounded-full bg-brand-100 text-xs font-semibold text-brand-700 dark:bg-brand-900/40 dark:text-brand-300 shrink-0"
          aria-hidden="true"
          title={user?.fullName ?? "Explorer"}
        >
          {user?.fullName?.slice(0, 2).toUpperCase() ?? "ST"}
        </div>
        {!collapsed && (
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-medium text-ink-900 dark:text-white">
              {user?.fullName ?? "Explorer"}
            </p>
            <p className="truncate text-xs text-ink-400 dark:text-ink-500">{user?.email}</p>
          </div>
        )}
        <button
          type="button"
          onClick={logout}
          aria-label="Log out"
          title="Log out"
          className="rounded-lg p-1.5 text-ink-400 hover:bg-ink-50 hover:text-ink-700 dark:hover:bg-ink-800 dark:hover:text-ink-200"
        >
          <LogOut className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
    </aside>
  );
}
