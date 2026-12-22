import { Compass } from "lucide-react";
import Link from "next/link";

import { cn } from "@/shared/lib/utils";

interface SmartTripLogoProps {
  href?: string;
  tone?: "light" | "dark" | "auto";
  size?: "sm" | "md";
  className?: string;
}

export function SmartTripLogo({
  href = "/",
  tone = "auto",
  size = "md",
  className,
}: SmartTripLogoProps) {
  const textToneClass =
    tone === "light"
      ? "text-white"
      : tone === "dark"
      ? "text-ink-900"
      : "text-ink-900 dark:text-white";

  const content = (
    <span className={cn("inline-flex items-center gap-2.5", className)}>
      <span
        className={cn(
          "inline-flex items-center justify-center rounded-xl bg-brand-500 text-white shadow-sm",
          size === "sm" ? "h-8 w-8" : "h-9 w-9"
        )}
      >
        <Compass className={size === "sm" ? "h-4 w-4" : "h-5 w-5"} aria-hidden="true" />
      </span>
      <span
        className={cn(
          "font-display font-semibold tracking-tight",
          size === "sm" ? "text-base" : "text-lg",
          textToneClass
        )}
      >
        SmartTrip <span className={tone === "light" ? "text-brand-300" : "text-brand-500"}>AI</span>
      </span>
    </span>
  );

  if (!href) return content;

  return (
    <Link href={href} className="inline-flex items-center rounded-lg focus:outline-none focus:ring-2 focus:ring-brand-500">
      {content}
    </Link>
  );
}
