"use client";

import { AnimatePresence, motion } from "framer-motion";
import { Menu, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { useAuthStore } from "@/features/authentication/store/authStore";
import { SmartTripLogo } from "@/shared/components/brand/SmartTripLogo";
import { Button } from "@/shared/components/ui/button";
import { cn } from "@/shared/lib/utils";

const NAV_LINKS = [
  { label: "Home", href: "#home" },
  { label: "Features", href: "#features" },
  { label: "How It Works", href: "#how-it-works" },
  { label: "Destinations", href: "#destinations" },
  { label: "About", href: "#why-smarttrip" },
];

export function LandingNavbar() {
  const [scrolled, setScrolled] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const user = useAuthStore((s) => s.user);
  const isHydrated = useAuthStore((s) => s.isHydrated);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 24);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  const showLightChrome = !scrolled && !mobileOpen;

  return (
    <header
      className={cn(
        "fixed inset-x-0 top-0 z-50 transition-all duration-300",
        scrolled || mobileOpen
          ? "border-b border-ink-100/80 bg-white/90 shadow-sm backdrop-blur-md dark:border-ink-700/80 dark:bg-ink-900/90"
          : "border-b border-transparent bg-transparent"
      )}
    >
      <nav
        aria-label="Primary navigation"
        className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8"
      >
        <SmartTripLogo href="/#home" tone={showLightChrome ? "light" : "auto"} />

        <div className="hidden items-center gap-7 md:flex">
          {NAV_LINKS.map((item) => (
            <a
              key={item.href}
              href={item.href}
              className={cn(
                "text-sm font-medium transition-colors",
                showLightChrome
                  ? "text-white/85 hover:text-white"
                  : "text-ink-700 hover:text-brand-600 dark:text-ink-200 dark:hover:text-brand-300"
              )}
            >
              {item.label}
            </a>
          ))}
        </div>

        <div className="hidden items-center gap-3 md:flex">
          {isHydrated && user ? (
            <>
              <Link
                href="/trip-planner"
                className={cn(
                  "rounded-xl px-3.5 py-2 text-sm font-medium transition-colors",
                  showLightChrome
                    ? "text-white/90 hover:bg-white/10"
                    : "text-ink-700 hover:bg-ink-50 dark:text-ink-100 dark:hover:bg-ink-800"
                )}
              >
                AI Planner
              </Link>
              <Link href="/home">
                <Button size="sm">Dashboard</Button>
              </Link>
            </>
          ) : (
            <>
              <Link
                href="/login"
                className={cn(
                  "rounded-xl px-4 py-2 text-sm font-medium transition-colors",
                  showLightChrome
                    ? "text-white hover:bg-white/10"
                    : "text-ink-700 hover:bg-ink-50 dark:text-ink-100 dark:hover:bg-ink-800"
                )}
              >
                Login
              </Link>
              <Link href="/signup">
                <Button size="sm" className="shadow-sm">
                  Get Started
                </Button>
              </Link>
            </>
          )}
        </div>

        <button
          type="button"
          onClick={() => setMobileOpen((prev) => !prev)}
          aria-expanded={mobileOpen}
          aria-label={mobileOpen ? "Close navigation menu" : "Open navigation menu"}
          className={cn(
            "inline-flex h-10 w-10 items-center justify-center rounded-xl transition-colors md:hidden",
            showLightChrome
              ? "text-white hover:bg-white/10"
              : "text-ink-800 hover:bg-ink-50 dark:text-white dark:hover:bg-ink-800"
          )}
        >
          {mobileOpen ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
        </button>
      </nav>

      <AnimatePresence>
        {mobileOpen && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: "auto" }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden border-t border-ink-100 bg-white px-4 pb-5 pt-3 dark:border-ink-700 dark:bg-ink-900 md:hidden"
          >
            <div className="flex flex-col gap-1">
              {NAV_LINKS.map((item) => (
                <a
                  key={item.href}
                  href={item.href}
                  onClick={() => setMobileOpen(false)}
                  className="rounded-xl px-3 py-2.5 text-sm font-medium text-ink-700 transition-colors hover:bg-brand-50 hover:text-brand-700 dark:text-ink-100 dark:hover:bg-ink-800"
                >
                  {item.label}
                </a>
              ))}
            </div>
            <div className="mt-4 flex flex-col gap-2 border-t border-ink-100 pt-4 dark:border-ink-700">
              {isHydrated && user ? (
                <Link href="/home" onClick={() => setMobileOpen(false)}>
                  <Button className="w-full">Open Dashboard</Button>
                </Link>
              ) : (
                <>
                  <Link href="/login" onClick={() => setMobileOpen(false)}>
                    <Button variant="outline" className="w-full">
                      Login
                    </Button>
                  </Link>
                  <Link href="/signup" onClick={() => setMobileOpen(false)}>
                    <Button className="w-full">Get Started</Button>
                  </Link>
                </>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </header>
  );
}
