import type { Metadata } from "next";
import Link from "next/link";

import { LandingFooter } from "@/features/landing/components/LandingFooter";
import { SmartTripLogo } from "@/shared/components/brand/SmartTripLogo";

export const metadata: Metadata = {
  title: "Privacy Policy — SmartTrip AI",
  description: "How SmartTrip AI collects, protects, and uses your account and travel planning data.",
};

export default function PrivacyPolicyPage() {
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
        <h1 className="font-display text-3xl font-bold tracking-tight">Privacy Policy</h1>
        <p className="mt-2 text-sm text-ink-400">Effective date: December 2026</p>

        <div className="mt-8 space-y-6 text-sm leading-relaxed text-ink-700 dark:text-ink-200">
          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              1. Authentication and Account Data
            </h2>
            <p className="mt-2">
              SmartTrip AI uses Firebase Authentication to manage account credentials, sign-in
              sessions, and email verification. Passwords are never stored in plaintext in
              application databases or logs. Your display name, email address, and saved travel
              preferences are stored in Cloud Firestore to personalize your trip plans.
            </p>
          </section>

          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              2. Travel Preferences and Cognitive Memory
            </h2>
            <p className="mt-2">
              Preferences, saved itineraries, diary entries, and explicit recommendation feedback
              are scoped to your authenticated account so SmartTrip AI can tailor future trips
              without sharing your personal travel history across other users.
            </p>
          </section>

          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              3. Third-Party Place and Weather Services
            </h2>
            <p className="mt-2">
              Destination queries may interact with Google Places, Google Maps, Geoapify, and
              Open-Meteo solely to retrieve venue coordinates, opening hours, routes, and weather
              forecasts for your requested trip destination.
            </p>
          </section>

          <section>
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              4. Contact
            </h2>
            <p className="mt-2">
              For privacy questions or account support, contact{" "}
              <a href="mailto:support@smarttrip.ai" className="font-medium text-brand-600 hover:underline">
                support@smarttrip.ai
              </a>
              .
            </p>
          </section>
        </div>
      </main>

      <LandingFooter />
    </div>
  );
}
