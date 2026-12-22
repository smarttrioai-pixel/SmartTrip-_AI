"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  BarChart3,
  BookOpen,
  Bot,
  Brain,
  Camera,
  Compass,
  LayoutDashboard,
  LogOut,
  MapPinned,
  Menu,
  MessageCircle,
  Navigation,
  User,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { useLogout } from "@/features/authentication/hooks/useAuth";
import { cn } from "@/shared/lib/utils";

const PRIMARY_ITEMS = [
  { href: "/home", label: "Home", icon: LayoutDashboard },
  { href: "/trip-planner", label: "Plan", icon: Compass },
  { href: "/chat", label: "Chat", icon: MessageCircle },
  { href: "/saved-trips", label: "Trips", icon: MapPinned },
];

const ALL_DRAWER_ITEMS = [
  { href: "/home", label: "Dashboard", icon: LayoutDashboard },
  { href: "/trip-planner", label: "AI Planner", icon: Compass },
  { href: "/navigation", label: "Navigation", icon: Navigation },
  { href: "/explore", label: "Explore Mode", icon: Camera },
  { href: "/tour-guide", label: "Travel Guide", icon: Bot },
  { href: "/chat", label: "AI Chat", icon: MessageCircle },
  { href: "/saved-trips", label: "Saved Trips", icon: MapPinned },
  { href: "/diary", label: "Travel Diary", icon: BookOpen },
  { href: "/analytics", label: "Analytics", icon: BarChart3 },
  { href: "/memory", label: "Cognitive Memory", icon: Brain },
  { href: "/profile", label: "Profile", icon: User },
];

export function MobileTabBar() {
  const pathname = usePathname();
  const logout = useLogout();
  const [drawerOpen, setDrawerOpen] = useState(false);

  return (
    <>
      <nav
        aria-label="Mobile navigation"
        className="fixed inset-x-0 bottom-0 z-30 flex border-t border-ink-100 bg-white/95 backdrop-blur dark:border-ink-700 dark:bg-ink-900/95 lg:hidden"
      >
        {PRIMARY_ITEMS.map((item) => {
          const isActive = pathname.startsWith(item.href);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex flex-1 flex-col items-center gap-1 py-2.5 text-[11px] font-medium",
                isActive ? "text-brand-600 dark:text-brand-300" : "text-ink-400"
              )}
            >
              <Icon className="h-5 w-5" aria-hidden="true" />
              {item.label}
            </Link>
          );
        })}

        <button
          type="button"
          onClick={() => setDrawerOpen(true)}
          aria-label="Open all modules menu"
          className="flex flex-1 flex-col items-center gap-1 py-2.5 text-[11px] font-medium text-ink-400 hover:text-ink-700"
        >
          <Menu className="h-5 w-5" aria-hidden="true" />
          More
        </button>
      </nav>

      <AnimatePresence>
        {drawerOpen && (
          <div className="fixed inset-0 z-50 lg:hidden">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setDrawerOpen(false)}
              className="absolute inset-0 bg-ink-900/50 backdrop-blur-xs"
            />
            <motion.div
              initial={{ x: "100%" }}
              animate={{ x: 0 }}
              exit={{ x: "100%" }}
              transition={{ duration: 0.22, ease: "easeOut" }}
              className="absolute inset-y-0 right-0 flex w-72 max-w-[85vw] flex-col bg-brand-900 p-4 text-white shadow-2xl"
            >
              <div className="mb-4 flex items-center justify-between border-b border-white/10 pb-3">
                <span className="font-display text-base font-semibold">
                  SmartTrip <span className="text-brand-300">AI</span>
                </span>
                <button
                  type="button"
                  onClick={() => setDrawerOpen(false)}
                  aria-label="Close menu"
                  className="rounded-lg p-1.5 text-brand-100 hover:bg-white/10"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>

              <div className="flex flex-1 flex-col gap-1 overflow-y-auto">
                {ALL_DRAWER_ITEMS.map((item) => {
                  const Icon = item.icon;
                  const active = pathname.startsWith(item.href);
                  return (
                    <Link
                      key={item.href}
                      href={item.href}
                      onClick={() => setDrawerOpen(false)}
                      className={cn(
                        "flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors",
                        active
                          ? "bg-white/15 text-white"
                          : "text-brand-100/85 hover:bg-white/10 hover:text-white"
                      )}
                    >
                      <Icon className="h-4 w-4 text-brand-300" aria-hidden="true" />
                      {item.label}
                    </Link>
                  );
                })}
              </div>

              <button
                type="button"
                onClick={() => {
                  setDrawerOpen(false);
                  logout();
                }}
                className="mt-3 flex items-center gap-3 rounded-xl border border-white/15 px-3 py-2.5 text-sm font-medium text-brand-100 hover:bg-white/10"
              >
                <LogOut className="h-4 w-4" aria-hidden="true" />
                Log out
              </button>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </>
  );
}
