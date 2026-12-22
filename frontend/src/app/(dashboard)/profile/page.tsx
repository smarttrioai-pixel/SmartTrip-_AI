"use client";

import { Download, KeyRound, LogOut, Shield, Trash2 } from "lucide-react";
import { getAuth, signOut } from "firebase/auth";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { firebaseApp } from "@/core/config/firebase";
import { useForgotPassword, useLogout } from "@/features/authentication/hooks/useAuth";
import { useAuthStore } from "@/features/authentication/store/authStore";
import { PreferencesForm } from "@/features/profile/components/PreferencesForm";
import { ProfileDetailsForm } from "@/features/profile/components/ProfileDetailsForm";
import { profileApi } from "@/features/profile/data/profileApi";
import { useProfile } from "@/features/profile/hooks/useProfile";
import { Button } from "@/shared/components/ui/button";
import { PageHeader } from "@/shared/components/ui/page-header";

export default function ProfilePage() {
  const router = useRouter();
  const logout = useLogout();
  const clearUser = useAuthStore((s) => s.clearUser);
  const forgotPassword = useForgotPassword();
  const { data: profile, isLoading, isError, error, refetch } = useProfile();

  const [resetSentMsg, setResetSentMsg] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const firebaseUser = typeof window !== "undefined" ? getAuth(firebaseApp).currentUser : null;
  const providerNames =
    firebaseUser?.providerData.map((p) =>
      p.providerId === "google.com" ? "Google" : p.providerId === "password" ? "Email & Password" : p.providerId
    ) ?? [];
  const hasPasswordProvider = firebaseUser?.providerData.some((p) => p.providerId === "password") ?? true;

  const handleExport = async () => {
    setExporting(true);
    try {
      await profileApi.exportPersonalData();
    } finally {
      setExporting(false);
    }
  };

  const handleDeleteAccount = async () => {
    setDeleting(true);
    setDeleteError(null);
    try {
      await profileApi.deleteAccount();
      await signOut(getAuth(firebaseApp)).catch(() => undefined);
      clearUser("unauthenticated", null);
      router.replace("/");
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Could not delete account.");
      setDeleting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl px-4 py-8 sm:px-6 lg:px-8">
      <PageHeader
        title="Profile & Settings"
        subtitle="Manage your personal information, travel preferences, security, and privacy controls."
      />

      <div className="mt-8 flex flex-col gap-6">
        {isLoading && (
          <div className="flex flex-col gap-4">
            <div className="h-40 animate-pulse rounded-2xl bg-ink-100 dark:bg-ink-800" />
            <div className="h-72 animate-pulse rounded-2xl bg-ink-100 dark:bg-ink-800" />
          </div>
        )}

        {isError && (
          <div className="rounded-2xl border border-sunset-500/30 bg-sunset-50 p-6 text-center">
            <p className="text-sm font-medium text-sunset-600">{error.message}</p>
            <button onClick={() => refetch()} className="mt-2 text-sm font-medium text-brand-600 hover:underline">
              Try again
            </button>
          </div>
        )}

        {profile && (
          <>
            <ProfileDetailsForm profile={profile} />
            <PreferencesForm profile={profile} />

            {/* Account & Security */}
            <section className="rounded-2xl border border-ink-100 bg-white p-6 dark:border-ink-700 dark:bg-ink-800">
              <div className="flex items-center gap-2">
                <Shield className="h-5 w-5 text-brand-600" aria-hidden="true" />
                <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
                  Account &amp; Security
                </h2>
              </div>

              <div className="mt-4 space-y-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-ink-100 bg-ink-50/70 px-4 py-3 dark:border-ink-700 dark:bg-ink-900/50">
                  <span className="text-ink-500">Authentication provider</span>
                  <span className="font-medium text-ink-900 dark:text-white">
                    {providerNames.length > 0 ? providerNames.join(", ") : "Firebase Authentication"}
                  </span>
                </div>

                {hasPasswordProvider && (
                  <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-ink-100 px-4 py-3 dark:border-ink-700">
                    <div>
                      <p className="font-medium text-ink-900 dark:text-white">Password management</p>
                      <p className="text-xs text-ink-400">
                        Send a Firebase password reset link to {profile.email}.
                      </p>
                    </div>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      isLoading={forgotPassword.isPending}
                      onClick={() => {
                        setResetSentMsg(null);
                        forgotPassword.mutate(profile.email, {
                          onSuccess: () =>
                            setResetSentMsg(`Password reset link sent to ${profile.email}.`),
                        });
                      }}
                      className="gap-1.5"
                    >
                      <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                      Reset password
                    </Button>
                  </div>
                )}

                {resetSentMsg && <p className="text-xs font-medium text-brand-600">{resetSentMsg}</p>}
                {forgotPassword.isError && (
                  <p className="text-xs font-medium text-sunset-600">{forgotPassword.error.message}</p>
                )}

                <div className="flex justify-end pt-1">
                  <Button type="button" variant="outline" size="sm" onClick={logout} className="gap-1.5">
                    <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
                    Sign out
                  </Button>
                </div>
              </div>
            </section>

            {/* Privacy & Data Controls */}
            <section className="rounded-2xl border border-ink-100 bg-white p-6 dark:border-ink-700 dark:bg-ink-800">
              <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
                Privacy &amp; Data
              </h2>
              <p className="mt-1 text-xs text-ink-400">
                Manage stored SCIF preferences, export a copy of your account records, or delete your account.
              </p>

              <div className="mt-4 flex flex-wrap items-center gap-3">
                <Link href="/memory">
                  <Button type="button" variant="outline" size="sm">
                    Manage stored preferences
                  </Button>
                </Link>

                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  isLoading={exporting}
                  onClick={() => void handleExport()}
                  className="gap-1.5"
                >
                  <Download className="h-3.5 w-3.5" aria-hidden="true" />
                  Export personal data
                </Button>

                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setDeleteOpen(true)}
                  className="gap-1.5 border-sunset-500/30 text-sunset-600 hover:bg-sunset-50"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Delete account
                </Button>
              </div>
            </section>
          </>
        )}
      </div>

      {deleteOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-ink-900/50 p-4 backdrop-blur-xs">
          <div className="w-full max-w-sm rounded-2xl border border-ink-100 bg-white p-6 shadow-xl dark:border-ink-700 dark:bg-ink-800">
            <h2 className="font-display text-lg font-semibold text-ink-900 dark:text-white">
              Delete your SmartTrip account?
            </h2>
            <p className="mt-2 text-sm text-ink-500 dark:text-ink-300">
              This permanently removes your profile, saved trips, chat history, and SCIF memory records.
            </p>
            {deleteError && <p className="mt-2 text-xs font-medium text-sunset-600">{deleteError}</p>}
            <div className="mt-5 flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => setDeleteOpen(false)}>
                Cancel
              </Button>
              <Button
                size="sm"
                isLoading={deleting}
                onClick={() => void handleDeleteAccount()}
                className="bg-sunset-600 hover:bg-sunset-500"
              >
                Permanently Delete
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
