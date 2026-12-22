"use client";

import { AlertTriangle } from "lucide-react";
import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
  fallbackTitle?: string;
}

interface State {
  hasError: boolean;
}

export class DashboardErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false };

  static getDerivedStateFromError(): State {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    if (process.env.NODE_ENV !== "production") {
      // eslint-disable-next-line no-console
      console.error("[DashboardErrorBoundary]", error.message, info.componentStack);
    }
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="rounded-2xl border border-ink-100 bg-white p-5 text-sm text-ink-600 dark:border-ink-700 dark:bg-ink-800 dark:text-ink-300">
          <div className="flex items-center gap-2 font-medium text-ink-900 dark:text-white">
            <AlertTriangle className="h-4 w-4 text-amber-500" aria-hidden="true" />
            <span>{this.props.fallbackTitle ?? "This section could not be displayed right now."}</span>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
