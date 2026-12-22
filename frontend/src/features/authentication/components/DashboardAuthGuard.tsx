"use client";

import { Loader2, RefreshCw } from "lucide-react";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import { logAuthDiagnostic } from "@/features/authentication/lib/authDiagnostics";
import { useAuthStore } from "@/features/authentication/store/authStore";
import { Button } from "@/shared/components/ui/button";

export function DashboardAuthGuard({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const status = useAuthStore((s) => s.status);
  const user = useAuthStore((s) => s.user);
  const authError = useAuthStore((s) => s.authError);

  useEffect(() => {
    if (status === "unauthenticated") {
      const target = `/login?redirectTo=${encodeURIComponent(pathname || "/home")}`;
      logAuthDiagnostic("protected_route_redirect_unauthenticated", {
        pathname: pathname || "/home",
      });
      router.replace(target);
    }
  }, [status, pathname, router]);

  if (status === "loading") {
    return (
      <div className="flex min-h-screen w-full flex-col items-center justify-center gap-3 bg-ink-50 dark:bg-ink-900">
        <Loader2 className="h-7 w-7 animate-spin text-brand-500" aria-hidden="true" />
        <p className="text-sm font-medium text-ink-600 dark:text-ink-300">
          Verifying your session…
        </p>
      </div>
    );
  }

  if (status === "error") {
    return (
      <div className="flex min-h-screen w-full items-center justify-center bg-ink-50 px-4 dark:bg-ink-900">
        <div className="max-w-sm rounded-2xl border border-ink-100 bg-white p-6 text-center shadow-card dark:border-ink-700 dark:bg-ink-800">
          <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
            Session verification unavailable
          </h2>
          <p className="mt-2 text-sm text-ink-400">
            {authError ?? "We couldn't verify your authentication session right now."}
          </p>
          <div className="mt-5 flex flex-col gap-2">
            <Button onClick={() => window.location.reload()} className="w-full gap-2">
              <RefreshCw className="h-4 w-4" aria-hidden="true" />
              Retry
            </Button>
            <Button
              variant="outline"
              onClick={() => router.replace("/login")}
              className="w-full"
            >
              Return to Login
            </Button>
          </div>
        </div>
      </div>
    );
  }

  if (status !== "authenticated" || !user) {
    return (
      <div className="flex min-h-screen w-full flex-col items-center justify-center gap-3 bg-ink-50 dark:bg-ink-900">
        <Loader2 className="h-7 w-7 animate-spin text-brand-500" aria-hidden="true" />
        <p className="text-sm font-medium text-ink-600 dark:text-ink-300">
          Redirecting to login…
        </p>
      </div>
    );
  }

  return <>{children}</>;
}
