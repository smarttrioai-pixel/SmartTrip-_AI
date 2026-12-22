import type { Metadata } from "next";

import { GoogleLoginButton } from "@/features/authentication/components/GoogleLoginButton";
import { LoginForm } from "@/features/authentication/components/LoginForm";

export const metadata: Metadata = {
  title: "Log in — SmartTrip AI",
  description: "Log in to SmartTrip AI to access your personalized itineraries and travel tools.",
};

export default function LoginPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="font-display text-2xl font-bold tracking-tight text-ink-900 dark:text-white">
          Welcome Back
        </h1>
        <p className="mt-1.5 text-sm text-ink-400">
          Log in to pick up your itinerary and travel preferences where you left off.
        </p>
      </div>

      <LoginForm />

      <div className="flex items-center gap-3">
        <div className="h-px flex-1 bg-ink-100 dark:bg-ink-700" />
        <span className="text-xs font-medium uppercase tracking-wide text-ink-400">or</span>
        <div className="h-px flex-1 bg-ink-100 dark:bg-ink-700" />
      </div>

      <GoogleLoginButton />
    </div>
  );
}
