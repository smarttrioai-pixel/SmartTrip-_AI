"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, CheckCircle2, RefreshCw } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";

import {
  useRefreshVerification,
  useResendVerification,
} from "@/features/authentication/hooks/useAuth";
import { profileDetailsSchema, type ProfileDetailsFormValues } from "@/features/profile/domain/schemas";
import type { Profile } from "@/features/profile/domain/types";
import { useUpdateFullName } from "@/features/profile/hooks/useProfile";
import { Button } from "@/shared/components/ui/button";
import { Input } from "@/shared/components/ui/input";

export function ProfileDetailsForm({ profile }: { profile: Profile }) {
  const updateFullName = useUpdateFullName();
  const resendVerification = useResendVerification();
  const refreshVerification = useRefreshVerification();
  const [verificationMessage, setVerificationMessage] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isDirty },
  } = useForm<ProfileDetailsFormValues>({
    resolver: zodResolver(profileDetailsSchema),
    mode: "onBlur",
    reValidateMode: "onChange",
    defaultValues: { fullName: profile.fullName },
  });

  const onSubmit = (values: ProfileDetailsFormValues) => updateFullName.mutate(values.fullName);

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-4 rounded-2xl border border-ink-100 bg-white p-6 dark:border-ink-700 dark:bg-ink-800">
      <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">Your details</h2>

      <Input label="Full name" error={errors.fullName?.message} {...register("fullName")} />
      <div className="flex flex-col gap-2">
        <Input label="Email" value={profile.email} disabled className="opacity-60" />
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-ink-100 bg-ink-50/70 px-3.5 py-2 text-xs dark:border-ink-700 dark:bg-ink-900/50">
          {profile.isEmailVerified ? (
            <span className="inline-flex items-center gap-1.5 font-medium text-brand-600">
              <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              Email verified
            </span>
          ) : (
            <>
              <span className="inline-flex items-center gap-1.5 font-medium text-amber-600">
                <AlertCircle className="h-3.5 w-3.5" aria-hidden="true" />
                Email not verified
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={resendVerification.isPending}
                  onClick={() => {
                    setVerificationMessage(null);
                    resendVerification.mutate(undefined, {
                      onSuccess: (result) => {
                        setVerificationMessage(
                          result.alreadyVerified
                            ? "Your email is verified."
                            : `Verification email sent to ${profile.email}.`
                        );
                      },
                    });
                  }}
                  className="font-medium text-brand-600 hover:underline disabled:opacity-50"
                >
                  {resendVerification.isPending ? "Sending..." : "Resend verification email"}
                </button>
                <span className="text-ink-300" aria-hidden="true">|</span>
                <button
                  type="button"
                  disabled={refreshVerification.isPending}
                  onClick={() => {
                    setVerificationMessage(null);
                    refreshVerification.mutate(undefined, {
                      onSuccess: (refreshed) => {
                        setVerificationMessage(
                          refreshed.isEmailVerified
                            ? "Your email is now verified."
                            : "Still pending verification. Check your inbox and try again."
                        );
                      },
                    });
                  }}
                  className="inline-flex items-center gap-1 font-medium text-ink-600 hover:underline disabled:opacity-50 dark:text-ink-300"
                >
                  <RefreshCw className="h-3 w-3" aria-hidden="true" />
                  Check status
                </button>
              </div>
            </>
          )}
        </div>
        {verificationMessage && (
          <p className="text-xs text-ink-600 dark:text-ink-300">{verificationMessage}</p>
        )}
        {(resendVerification.isError || refreshVerification.isError) && (
          <p className="text-xs font-medium text-sunset-600">
            {resendVerification.error?.message ?? refreshVerification.error?.message}
          </p>
        )}
      </div>

      <div className="flex items-center gap-3">
        <Button type="submit" isLoading={updateFullName.isPending} disabled={!isDirty}>
          Save changes
        </Button>
        {updateFullName.isSuccess && (
          <span className="flex items-center gap-1.5 text-sm text-brand-600">
            <CheckCircle2 className="h-4 w-4" /> Saved
          </span>
        )}
        {updateFullName.isError && (
          <span className="text-sm text-sunset-600">{updateFullName.error.message}</span>
        )}
      </div>
    </form>
  );
}
