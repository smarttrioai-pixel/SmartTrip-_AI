import Link from "next/link";

import { SmartTripLogo } from "@/shared/components/brand/SmartTripLogo";

export function LandingFooter() {
  return (
    <footer className="border-t border-ink-100 bg-ink-50/70 dark:border-ink-700 dark:bg-ink-900">
      <div className="mx-auto max-w-7xl px-4 py-12 sm:px-6 lg:px-8">
        <div className="grid gap-10 md:grid-cols-12">
          <div className="md:col-span-5">
            <SmartTripLogo href="/#home" />
            <p className="mt-3 max-w-sm text-sm leading-relaxed text-ink-400">
              SmartTrip AI is a cognitive memory-augmented travel planning platform designed to turn
              your preferences into personalized, place-verified itineraries.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-8 sm:grid-cols-3 md:col-span-7">
            <div>
              <h3 className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                Platform
              </h3>
              <ul className="mt-3 space-y-2 text-sm text-ink-400">
                <li>
                  <a href="/#features" className="hover:text-brand-600">
                    Features
                  </a>
                </li>
                <li>
                  <a href="/#how-it-works" className="hover:text-brand-600">
                    How It Works
                  </a>
                </li>
                <li>
                  <a href="/#destinations" className="hover:text-brand-600">
                    Destinations
                  </a>
                </li>
                <li>
                  <a href="/#why-smarttrip" className="hover:text-brand-600">
                    About SmartTrip AI
                  </a>
                </li>
              </ul>
            </div>

            <div>
              <h3 className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                Account
              </h3>
              <ul className="mt-3 space-y-2 text-sm text-ink-400">
                <li>
                  <Link href="/login" className="hover:text-brand-600">
                    Log in
                  </Link>
                </li>
                <li>
                  <Link href="/signup" className="hover:text-brand-600">
                    Create account
                  </Link>
                </li>
                <li>
                  <Link href="/forgot-password" className="hover:text-brand-600">
                    Reset password
                  </Link>
                </li>
              </ul>
            </div>

            <div>
              <h3 className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                Legal &amp; Support
              </h3>
              <ul className="mt-3 space-y-2 text-sm text-ink-400">
                <li>
                  <Link href="/privacy" className="hover:text-brand-600">
                    Privacy Policy
                  </Link>
                </li>
                <li>
                  <Link href="/terms" className="hover:text-brand-600">
                    Terms and Conditions
                  </Link>
                </li>
                <li>
                  <a href="mailto:support@smarttrip.ai" className="hover:text-brand-600">
                    Contact
                  </a>
                </li>
              </ul>
            </div>
          </div>
        </div>

        <div className="mt-10 flex flex-col items-center justify-between gap-3 border-t border-ink-100 pt-6 text-xs text-ink-400 dark:border-ink-700 sm:flex-row">
          <p>&copy; {new Date().getFullYear()} SmartTrip AI. All rights reserved.</p>
          <p>Built with Firebase Authentication, Google Places, and cognitive planning.</p>
        </div>
      </div>
    </footer>
  );
}
