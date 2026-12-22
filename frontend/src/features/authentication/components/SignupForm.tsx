"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Check, CheckCircle2, MailCheck, RefreshCw, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";

import {
  evaluatePasswordStrength,
  signupSchema,
  type SignupFormValues,
} from "@/features/authentication/domain/schemas";
import {
  useRefreshVerification,
  useResendVerification,
  useSignup,
} from "@/features/authentication/hooks/useAuth";
import { Button } from "@/shared/components/ui/button";
import { Input } from "@/shared/components/ui/input";
import { cn } from "@/shared/lib/utils";

const STRENGTH_BAR_COLORS: Record<number, string> = {
  1: "bg-sunset-500",
  2: "bg-amber-400",
  3: "bg-brand-400",
  4: "bg-brand-500",
};

const STRENGTH_TEXT_COLORS: Record<number, string> = {
  1: "text-sunset-600",
  2: "text-amber-600",
  3: "text-brand-600",
  4: "text-brand-600",
};

export function SignupForm() {
  const router = useRouter();
  const signup = useSignup();
  const resendVerification = useResendVerification();
  const refreshVerification = useRefreshVerification();
  const [verificationFeedback, setVerificationFeedback] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    watch,
    formState: { errors, touchedFields, dirtyFields },
  } = useForm<SignupFormValues>({
    resolver: zodResolver(signupSchema),
    mode: "onBlur",
    reValidateMode: "onChange",
    defaultValues: { termsAccepted: false },
  });

  const fullNameValue = watch("fullName") ?? "";
  const emailValue = watch("email") ?? "";
  const passwordValue = watch("password") ?? "";
  const confirmPasswordValue = watch("confirmPassword") ?? "";

  const isFieldValid = (name: keyof SignupFormValues, value: string) =>
    Boolean((touchedFields[name] || dirtyFields[name]) && value.length > 0 && !errors[name]);

  const strength = evaluatePasswordStrength(passwordValue);
  const showStrengthPanel = Boolean(passwordValue.length > 0 || touchedFields.password);

  const onSubmit = (values: SignupFormValues) =>
    signup.mutate({
      fullName: values.fullName,
      email: values.email,
      password: values.password,
    });

  if (signup.isSuccess) {
    const { user, verificationEmailSent } = signup.data;
    return (
      <div className="flex flex-col gap-5 rounded-2xl border border-brand-200 bg-brand-50/70 p-6 dark:border-brand-800 dark:bg-brand-900/20">
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-500 text-white">
            <MailCheck className="h-5 w-5" aria-hidden="true" />
          </div>
          <div className="space-y-1">
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              Verify your email
            </h2>
            <p className="text-sm text-ink-600 dark:text-ink-200">
              {verificationEmailSent
                ? `We sent a verification link to ${user.email}. Click the link in your inbox to verify your account.`
                : `Your account (${user.email}) was created, but we could not send the verification email automatically. Use the resend button below.`}
            </p>
          </div>
        </div>

        <div className="flex items-center justify-between rounded-xl border border-ink-100 bg-white px-4 py-2.5 text-sm dark:border-ink-700 dark:bg-ink-900">
          <span className="text-ink-500 dark:text-ink-300">Status</span>
          {user.isEmailVerified ? (
            <span className="inline-flex items-center gap-1.5 font-medium text-brand-600">
              <CheckCircle2 className="h-4 w-4" aria-hidden="true" />
              Verified
            </span>
          ) : (
            <span className="font-medium text-amber-600">Pending verification</span>
          )}
        </div>

        {verificationFeedback && (
          <p role="status" className="rounded-lg bg-white px-4 py-2.5 text-sm text-ink-700 dark:bg-ink-900 dark:text-ink-200">
            {verificationFeedback}
          </p>
        )}

        {(resendVerification.isError || refreshVerification.isError) && (
          <p role="alert" className="rounded-lg bg-sunset-50 px-4 py-2.5 text-sm font-medium text-sunset-600">
            {resendVerification.error?.message ?? refreshVerification.error?.message}
          </p>
        )}

        <div className="flex flex-col gap-2.5">
          <Button
            type="button"
            size="lg"
            isLoading={refreshVerification.isPending}
            onClick={() => {
              setVerificationFeedback(null);
              refreshVerification.mutate(undefined, {
                onSuccess: (refreshed) => {
                  if (refreshed.isEmailVerified) {
                    router.replace("/home");
                  } else {
                    setVerificationFeedback("Not verified yet. Open the link in your inbox, then check again.");
                  }
                },
              });
            }}
            className="w-full"
          >
            <RefreshCw className="mr-2 h-4 w-4" aria-hidden="true" />
            I&rsquo;ve verified my email
          </Button>

          <Button
            type="button"
            variant="outline"
            size="lg"
            isLoading={resendVerification.isPending}
            onClick={() => {
              setVerificationFeedback(null);
              resendVerification.mutate(undefined, {
                onSuccess: (result) => {
                  if (result.alreadyVerified) {
                    router.replace("/home");
                  } else {
                    setVerificationFeedback(`Verification email sent to ${user.email}.`);
                  }
                },
              });
            }}
            className="w-full"
          >
            Resend verification email
          </Button>

          <Button
            type="button"
            variant="ghost"
            size="default"
            onClick={() => router.replace("/home")}
            className="w-full"
          >
            Continue to dashboard
          </Button>
        </div>
      </div>
    );
  }

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-4" noValidate>
      <Input
        label="Full name"
        autoComplete="name"
        placeholder="Navaneeth Chowdary"
        error={errors.fullName?.message}
        isValid={isFieldValid("fullName", fullNameValue)}
        {...register("fullName")}
      />
      <Input
        label="Email"
        type="email"
        autoComplete="email"
        placeholder="you@example.com"
        error={errors.email?.message}
        isValid={isFieldValid("email", emailValue)}
        {...register("email")}
      />
      <div className="flex flex-col gap-2">
        <Input
          label="Password"
          type="password"
          autoComplete="new-password"
          placeholder="At least 8 characters"
          showPasswordToggle
          error={errors.password?.message}
          isValid={isFieldValid("password", passwordValue)}
          {...register("password")}
        />
        {showStrengthPanel && (
          <div className="rounded-xl border border-ink-100 bg-ink-50/70 p-3 dark:border-ink-700 dark:bg-ink-900/60">
            <div className="mb-2 flex items-center justify-between text-xs">
              <span className="font-medium text-ink-600 dark:text-ink-300">Password strength</span>
              <span className={cn("font-semibold", STRENGTH_TEXT_COLORS[strength.score] ?? "text-ink-400")}>
                {strength.label}
              </span>
            </div>
            <div className="mb-2.5 grid grid-cols-4 gap-1.5" aria-hidden="true">
              {[1, 2, 3, 4].map((segment) => (
                <div
                  key={segment}
                  className={cn(
                    "h-1.5 rounded-full transition-colors",
                    strength.score >= segment
                      ? STRENGTH_BAR_COLORS[strength.score]
                      : "bg-ink-100 dark:bg-ink-700"
                  )}
                />
              ))}
            </div>
            <ul className="grid grid-cols-2 gap-x-3 gap-y-1 text-xs">
              {[
                { ok: strength.checks.minLength, label: "8+ characters" },
                { ok: strength.checks.hasUppercase, label: "Uppercase letter" },
                { ok: strength.checks.hasLowercase, label: "Lowercase letter" },
                { ok: strength.checks.hasNumber, label: "Number" },
                { ok: strength.checks.hasSpecial, label: "Special character" },
              ].map((rule) => (
                <li
                  key={rule.label}
                  className={cn(
                    "flex items-center gap-1.5",
                    rule.ok ? "text-brand-600" : "text-ink-400"
                  )}
                >
                  {rule.ok ? (
                    <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  ) : (
                    <X className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  )}
                  <span>{rule.label}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>

      <Input
        label="Confirm password"
        type="password"
        autoComplete="new-password"
        placeholder="Re-enter your password"
        showPasswordToggle
        error={errors.confirmPassword?.message}
        isValid={isFieldValid("confirmPassword", confirmPasswordValue)}
        {...register("confirmPassword")}
      />

      <div className="flex flex-col gap-1">
        <label className="inline-flex cursor-pointer items-start gap-2.5 text-xs leading-relaxed text-ink-600 dark:text-ink-300">
          <input
            type="checkbox"
            className="mt-0.5 h-4 w-4 rounded border-ink-200 text-brand-500 focus:ring-brand-500 dark:border-ink-700 dark:bg-ink-900"
            {...register("termsAccepted")}
          />
          <span>
            I agree to the{" "}
            <Link href="/terms" className="font-medium text-brand-600 hover:underline">
              Terms and Conditions
            </Link>{" "}
            and{" "}
            <Link href="/privacy" className="font-medium text-brand-600 hover:underline">
              Privacy Policy
            </Link>
            .
          </span>
        </label>
        {errors.termsAccepted && (
          <p className="text-xs font-medium text-sunset-600">
            {errors.termsAccepted.message}
          </p>
        )}
      </div>

      {signup.isError && (
        <p role="alert" className="rounded-lg bg-sunset-50 px-4 py-2.5 text-sm font-medium text-sunset-600">
          {signup.error.message}
        </p>
      )}

      <Button
        type="submit"
        size="lg"
        isLoading={signup.isPending}
        disabled={signup.isPending}
        className="w-full"
      >
        Create account
      </Button>

      <p className="text-center text-sm text-ink-400">
        Already have an account?{" "}
        <Link href="/login" className="font-medium text-brand-600 hover:underline">
          Log in
        </Link>
      </p>
    </form>
  );
}
