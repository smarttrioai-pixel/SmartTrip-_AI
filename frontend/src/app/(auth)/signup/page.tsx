import type { Metadata } from "next";

import { GoogleLoginButton } from "@/features/authentication/components/GoogleLoginButton";
import { SignupForm } from "@/features/authentication/components/SignupForm";

export const metadata: Metadata = {
  title: "Create account — SmartTrip AI",
  description: "Create a free SmartTrip AI account for personalized itineraries and smart navigation.",
};

export default function SignupPage() {
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="font-display text-2xl font-bold tracking-tight text-ink-900 dark:text-white">
          Create Your Account
        </h1>
        <p className="mt-1.5 text-sm text-ink-400">
          Start planning personalized, place-verified trips with SmartTrip AI.
        </p>
      </div>

      <SignupForm />

      <div className="flex items-center gap-3">
        <div className="h-px flex-1 bg-ink-100 dark:bg-ink-700" />
        <span className="text-xs font-medium uppercase tracking-wide text-ink-400">or</span>
        <div className="h-px flex-1 bg-ink-100 dark:bg-ink-700" />
      </div>

      <GoogleLoginButton />
    </div>
  );
}
