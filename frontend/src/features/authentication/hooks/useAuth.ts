"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  GoogleAuthProvider,
  browserLocalPersistence,
  browserSessionPersistence,
  createUserWithEmailAndPassword,
  getAuth,
  reload,
  sendEmailVerification,
  sendPasswordResetEmail,
  setPersistence,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut,
  updateProfile as updateFirebaseProfile,
} from "firebase/auth";
import { useRouter } from "next/navigation";

import type { ApiError } from "@/core/api/apiClient";
import { firebaseApp } from "@/core/config/firebase";
import { authApi } from "@/features/authentication/data/authApi";
import { toApiError } from "@/features/authentication/domain/firebaseErrors";
import type { LoginPayload, SignupPayload, User } from "@/features/authentication/domain/types";
import {
  logAuthDiagnostic,
  readRedirectTargetFromWindow,
} from "@/features/authentication/lib/authDiagnostics";
import { useAuthStore } from "@/features/authentication/store/authStore";

const auth = () => getAuth(firebaseApp);

export interface SignupResult {
  user: User;
  verificationEmailSent: boolean;
}

async function syncProfileWithRetry(fullName: string): Promise<User> {
  try {
    return await authApi.syncProfile(fullName);
  } catch (firstErr) {
    // Brief single retry in case Firebase token issuance lags right after account creation.
    await new Promise((resolve) => setTimeout(resolve, 400));
    try {
      return await authApi.syncProfile(fullName);
    } catch {
      throw firstErr;
    }
  }
}

/**
 * Email/password signup via backend pre-validation + Firebase Auth + Firestore profile sync
 * + Firebase verification email dispatch.
 */
export function useSignup() {
  const setUser = useAuthStore((s) => s.setUser);
  const queryClient = useQueryClient();

  return useMutation<SignupResult, ApiError, SignupPayload>({
    mutationFn: async (payload) => {
      try {
        const validated = await authApi.validateRegistration(payload);
        const credential = await createUserWithEmailAndPassword(
          auth(),
          validated.normalizedEmail,
          payload.password
        );

        let user: User;
        try {
          await updateFirebaseProfile(credential.user, {
            displayName: validated.normalizedFullName,
          });
          await credential.user.getIdToken(true);
          user = await syncProfileWithRetry(validated.normalizedFullName);
        } catch (syncError) {
          // Avoid leaving an orphaned Firebase Auth user without a Firestore profile.
          await credential.user.delete().catch(() => undefined);
          throw syncError;
        }

        let verificationEmailSent = true;
        try {
          await sendEmailVerification(credential.user);
        } catch {
          verificationEmailSent = false;
        }

        setUser(user);
        queryClient.setQueryData(["profile"], user);
        return { user, verificationEmailSent };
      } catch (error) {
        throw toApiError(error);
      }
    },
  });
}

/** Resends the Firebase email verification link for the currently signed-in user. */
export function useResendVerification() {
  const setUser = useAuthStore((s) => s.setUser);
  const queryClient = useQueryClient();

  return useMutation<{ alreadyVerified: boolean }, ApiError, void>({
    mutationFn: async () => {
      const currentUser = auth().currentUser;
      if (!currentUser) {
        throw { status: 401, message: "Please log in again to resend your verification email." } satisfies ApiError;
      }
      try {
        await reload(currentUser);
        if (currentUser.emailVerified) {
          await currentUser.getIdToken(true);
          const refreshed = await authApi.syncProfile();
          setUser(refreshed);
          queryClient.setQueryData(["profile"], refreshed);
          return { alreadyVerified: true };
        }
        await sendEmailVerification(currentUser);
        return { alreadyVerified: false };
      } catch (error) {
        throw toApiError(error);
      }
    },
  });
}

/** Reloads Firebase user state and refreshes the backend verification status. */
export function useRefreshVerification() {
  const setUser = useAuthStore((s) => s.setUser);
  const queryClient = useQueryClient();

  return useMutation<User, ApiError, void>({
    mutationFn: async () => {
      const currentUser = auth().currentUser;
      if (!currentUser) {
        throw { status: 401, message: "Please log in again to check your verification status." } satisfies ApiError;
      }
      try {
        await reload(currentUser);
        await currentUser.getIdToken(true);
        const refreshed = await authApi.syncProfile();
        setUser(refreshed);
        queryClient.setQueryData(["profile"], refreshed);
        return refreshed;
      } catch (error) {
        throw toApiError(error);
      }
    },
  });
}

/** Email/password login via Firebase. */
export function useLogin() {
  const setUser = useAuthStore((s) => s.setUser);
  const router = useRouter();

  return useMutation<void, ApiError, LoginPayload>({
    mutationFn: async (payload) => {
      try {
        const persistent = payload.rememberMe !== false;
        await setPersistence(
          auth(),
          persistent ? browserLocalPersistence : browserSessionPersistence
        );
        await signInWithEmailAndPassword(auth(), payload.email.trim().toLowerCase(), payload.password);
        const user = await authApi.syncProfile();
        setUser(user, persistent);
        logAuthDiagnostic("login_success", { uid: user.id, persistent });
      } catch (error) {
        throw toApiError(error);
      }
    },
    onSuccess: () => {
      const target = readRedirectTargetFromWindow("/home");
      logAuthDiagnostic("login_redirect", { target });
      router.replace(target);
    },
  });
}

/** "Continue with Google" — popup sign-in, no arguments needed. */
export function useGoogleLogin() {
  const setUser = useAuthStore((s) => s.setUser);
  const router = useRouter();

  return useMutation<void, ApiError, void>({
    mutationFn: async () => {
      try {
        const provider = new GoogleAuthProvider();
        const credential = await signInWithPopup(auth(), provider);
        const user = await authApi.syncProfile(credential.user.displayName ?? undefined);
        setUser(user, true);
        logAuthDiagnostic("google_login_success", { uid: user.id });
      } catch (error) {
        throw toApiError(error);
      }
    },
    onSuccess: () => {
      const target = readRedirectTargetFromWindow("/home");
      logAuthDiagnostic("google_login_redirect", { target });
      router.replace(target);
    },
  });
}

export function useForgotPassword() {
  return useMutation<void, ApiError, string>({
    mutationFn: async (email) => {
      try {
        await sendPasswordResetEmail(auth(), email.trim().toLowerCase());
      } catch (error) {
        throw toApiError(error);
      }
    },
  });
}

/** Fetches the current profile from our backend; disabled until a session exists. */
export function useCurrentUser() {
  const isAuthenticated = useAuthStore((s) => s.status === "authenticated" && Boolean(s.user));
  return useQuery({
    queryKey: ["profile"],
    queryFn: authApi.getCurrentProfile,
    enabled: isAuthenticated,
    staleTime: 5 * 60 * 1000,
  });
}

export function useLogout() {
  const clearUser = useAuthStore((s) => s.clearUser);
  const queryClient = useQueryClient();
  const router = useRouter();

  return () => {
    logAuthDiagnostic("user_logout");
    void signOut(auth());
    clearUser("unauthenticated", null);
    queryClient.clear();
    router.replace("/login");
  };
}
