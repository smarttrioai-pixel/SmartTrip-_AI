import Link from "next/link";
import type { ReactNode } from "react";

import {
  AuthCardContainer,
  AuthVisualPanel,
} from "@/features/authentication/components/AuthVisualPanel";
import { SmartTripLogo } from "@/shared/components/brand/SmartTripLogo";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="grid min-h-screen bg-ink-50/70 dark:bg-ink-900 lg:grid-cols-2">
      <AuthVisualPanel />

      <div className="flex flex-col justify-between px-4 py-6 sm:px-8 sm:py-10">
        <div className="flex items-center justify-between lg:hidden">
          <SmartTripLogo href="/" size="sm" />
          <Link href="/" className="text-xs font-medium text-brand-600 hover:underline">
            Home
          </Link>
        </div>

        <main className="my-auto flex items-center justify-center py-8">
          <AuthCardContainer>{children}</AuthCardContainer>
        </main>

        <p className="text-center text-xs text-ink-400">
          Protected by Firebase Authentication &amp; encrypted transport.
        </p>
      </div>
    </div>
  );
}
