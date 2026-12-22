import type { Metadata } from "next";
import Link from "next/link";

import { LandingFooter } from "@/features/landing/components/LandingFooter";
import { SmartTripLogo } from "@/shared/components/brand/SmartTripLogo";

export const metadata: Metadata = {
  title: "Terms and Conditions — SmartTrip AI",
  description: "Terms of use for SmartTrip AI travel planning and navigation services.",
};

export default function TermsPage() {
  return (
    <div className="flex min-h-screen flex-col bg-white text-ink-900 dark:bg-ink-900 dark:text-white">
      <header className="border-b border-ink-100 px-4 py-4 dark:border-ink-700 sm:px-6 lg:px-8">
        <div className="mx-auto flex max-w-4xl items-center justify-between">
          <SmartTripLogo href="/" />
          <Link href="/signup" className="text-sm font-medium text-brand-600 hover:underline">
            Create account
          </Link>
        </div>
      </header>

      <main className="mx-auto w-full max-w-4xl flex-1 px-4 py-12 sm:px-6 lg:px-8">
        <h1 className="font-display text-3xl font-bold tracking-tight">Terms and Conditions</h1>
        <p className="mt-2 text-sm text-ink-400">Effective date: December 2026</p>

        <div className="mt-8 space-y-6 text-sm leading-relaxed text-ink-700 dark:text-ink-200">
          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              1. Travel Planning Assistance
            </h2>
            <p className="mt-2">
              SmartTrip AI provides AI-assisted travel itineraries, place suggestions, and route
              guidance. Opening hours, transit schedules, pricing estimates, and local conditions
              should always be confirmed with official venue or transit operators before travel.
            </p>
          </section>

          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              2. Account Responsibilities
            </h2>
            <p className="mt-2">
              You agree to provide accurate registration information, verify your email address, and
              keep your login credentials secure. Automated abuse, scraping, or unauthorized access
              to other users&rsquo; data is prohibited.
            </p>
          </section>

          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              3. Service Availability
            </h2>
            <p className="mt-2">
              SmartTrip AI relies on external mapping, place discovery, weather, and AI model
              providers. Features may evolve or adjust gracefully if an upstream provider is
              temporarily unavailable.
            </p>
          </section>
        </div>
      </main>

      <LandingFooter />
    </div>
  );
}
