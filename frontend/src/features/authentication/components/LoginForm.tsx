"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useForm } from "react-hook-form";

import { loginSchema, type LoginFormValues } from "@/features/authentication/domain/schemas";
import { useLogin } from "@/features/authentication/hooks/useAuth";
import {
  logAuthDiagnostic,
  readRedirectTargetFromWindow,
} from "@/features/authentication/lib/authDiagnostics";
import { useAuthStore } from "@/features/authentication/store/authStore";
import { Button } from "@/shared/components/ui/button";
import { Input } from "@/shared/components/ui/input";

export function LoginForm() {
  const router = useRouter();
  const status = useAuthStore((s) => s.status);
  const user = useAuthStore((s) => s.user);
  const login = useLogin();

  useEffect(() => {
    if (status === "authenticated" && user) {
      const target = readRedirectTargetFromWindow("/home");
      logAuthDiagnostic("login_page_auto_redirect_authenticated", { target });
      router.replace(target);
    }
  }, [status, user, router]);
  const {
    register,
    handleSubmit,
    formState: { errors },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    mode: "onBlur",
    reValidateMode: "onChange",
    defaultValues: { rememberMe: true },
  });

  const onSubmit = (values: LoginFormValues) => login.mutate(values);

  return (
    <form onSubmit={handleSubmit(onSubmit)} className="flex flex-col gap-5" noValidate>
      <Input
        label="Email"
        type="email"
        autoComplete="email"
        placeholder="you@example.com"
        error={errors.email?.message}
        {...register("email")}
      />
      <Input
        label="Password"
        type="password"
        autoComplete="current-password"
        placeholder="Enter your password"
        showPasswordToggle
        error={errors.password?.message}
        {...register("password")}
      />

      <div className="flex items-center justify-between gap-2 text-sm">
        <label className="inline-flex cursor-pointer items-center gap-2 text-ink-600 dark:text-ink-300">
          <input
            type="checkbox"
            className="h-4 w-4 rounded border-ink-200 text-brand-500 focus:ring-brand-500 dark:border-ink-700 dark:bg-ink-900"
            {...register("rememberMe")}
          />
          <span>Remember me</span>
        </label>

        <Link href="/forgot-password" className="font-medium text-brand-600 hover:underline">
          Forgot password?
        </Link>
      </div>

      {login.isError && (
        <p role="alert" className="rounded-lg bg-sunset-50 px-4 py-2.5 text-sm font-medium text-sunset-600">
          {login.error.message}
        </p>
      )}

      <Button
        type="submit"
        size="lg"
        isLoading={login.isPending}
        disabled={login.isPending}
        className="w-full"
      >
        Log in
      </Button>

      <p className="text-center text-sm text-ink-400">
        New to SmartTrip?{" "}
        <Link href="/signup" className="font-medium text-brand-600 hover:underline">
          Create an account
        </Link>
      </p>
    </form>
  );
}
