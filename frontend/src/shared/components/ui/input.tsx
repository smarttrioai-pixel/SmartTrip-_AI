"use client";

import { CheckCircle2, Eye, EyeOff } from "lucide-react";
import { forwardRef, useState, type InputHTMLAttributes } from "react";

import { cn } from "@/shared/lib/utils";

export interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  label: string;
  error?: string;
  isValid?: boolean;
  showPasswordToggle?: boolean;
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
  ({ className, label, error, isValid, showPasswordToggle, type, id, ...props }, ref) => {
    const [showPassword, setShowPassword] = useState(false);
    const inputId = id ?? props.name;
    const isPasswordField = showPasswordToggle && type === "password";
    const resolvedType = isPasswordField ? (showPassword ? "text" : "password") : type;
    const showValidIndicator = Boolean(isValid && !error);

    return (
      <div className="flex flex-col gap-1.5">
        <label htmlFor={inputId} className="text-sm font-medium text-ink-700 dark:text-ink-100">
          {label}
        </label>
        <div className="relative">
          <input
            id={inputId}
            ref={ref}
            type={resolvedType}
            aria-invalid={Boolean(error)}
            aria-describedby={error ? `${inputId}-error` : undefined}
            className={cn(
              "h-11 w-full rounded-xl border border-ink-100 bg-white px-4 text-sm text-ink-900 outline-none transition-colors placeholder:text-ink-400 focus:border-brand-500 focus:ring-1 focus:ring-brand-500 dark:border-ink-700 dark:bg-ink-900 dark:text-white",
              (showValidIndicator || isPasswordField) && "pr-11",
              showValidIndicator && isPasswordField && "pr-16",
              showValidIndicator && "border-brand-500 focus:border-brand-500 focus:ring-brand-500",
              error && "border-sunset-500 focus:border-sunset-500 focus:ring-sunset-500",
              className
            )}
            {...props}
          />
          <div className="absolute inset-y-0 right-3 flex items-center gap-1.5">
            {showValidIndicator && (
              <CheckCircle2
                className="h-4 w-4 text-brand-500"
                aria-label="Valid"
              />
            )}
            {isPasswordField && (
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? `Hide ${label.toLowerCase()}` : `Show ${label.toLowerCase()}`}
                className="rounded-md p-1 text-ink-400 transition-colors hover:text-ink-700 focus:outline-none focus:ring-2 focus:ring-brand-500 dark:hover:text-ink-200"
              >
                {showPassword ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </button>
            )}
          </div>
        </div>
        {error && (
          <p id={`${inputId}-error`} className="text-xs font-medium text-sunset-600">
            {error}
          </p>
        )}
      </div>
    );
  }
);
Input.displayName = "Input";
