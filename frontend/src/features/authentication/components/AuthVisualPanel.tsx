"use client";

import { motion } from "framer-motion";
import { Brain, CalendarRange, MapPin, Navigation, Sparkles } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import type { ReactNode } from "react";

import { SmartTripLogo } from "@/shared/components/brand/SmartTripLogo";
import { FloatingCard } from "@/shared/components/motion/MotionPrimitives";

const FEATURE_BADGES = [
  { icon: CalendarRange, label: "AI Trip Planner" },
  { icon: Navigation, label: "Smart Navigation" },
  { icon: Sparkles, label: "Personalized Recommendations" },
  { icon: Brain, label: "Cognitive Memory" },
];

const AUTH_ROUTE_PATH = "M 24 140 C 75 95, 110 115, 160 74 S 245 36, 300 22";
const AUTH_STOPS = [
  { x: 24, y: 140 },
  { x: 160, y: 74 },
  { x: 300, y: 22 },
];

export function AuthVisualPanel() {
  return (
    <aside className="relative hidden overflow-hidden bg-brand-900 lg:flex lg:flex-col lg:justify-between lg:p-10 xl:p-12">
      {/* Travel photography backdrop */}
      <Image
        src="/images/auth-traveler.jpg"
        alt="Traveler overlooking misty green mountain valley at sunrise"
        fill
        priority
        sizes="50vw"
        className="object-cover object-center"
      />
      <div className="absolute inset-0 bg-gradient-to-br from-brand-900/90 via-brand-900/80 to-ink-900/85" />

      {/* Subtle ambient glow */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-20 top-16 h-72 w-72 rounded-full bg-brand-300/15 blur-3xl"
      />

      {/* Top row: Brand & Back home */}
      <div className="relative z-10 flex items-center justify-between">
        <SmartTripLogo href="/" tone="light" />
        <Link
          href="/"
          className="rounded-full border border-white/20 bg-white/10 px-3.5 py-1.5 text-xs font-medium text-white/90 backdrop-blur-sm transition-colors hover:bg-white/20"
        >
          Back to home
        </Link>
      </div>

      {/* Middle showcase: Animated travel route + floating destination cards */}
      <div className="relative z-10 my-8 flex flex-col gap-6">
        <div className="relative rounded-2xl border border-white/15 bg-white/10 p-5 backdrop-blur-md">
          <svg
            viewBox="0 0 324 162"
            className="h-32 w-full"
            fill="none"
            aria-hidden="true"
          >
            <path
              d={AUTH_ROUTE_PATH}
              stroke="rgba(255,255,255,0.22)"
              strokeWidth="2.5"
              strokeDasharray="5 7"
            />
            <motion.path
              d={AUTH_ROUTE_PATH}
              stroke="#7fe6b3"
              strokeWidth="2.5"
              strokeLinecap="round"
              initial={{ pathLength: 0 }}
              animate={{ pathLength: 1 }}
              transition={{ duration: 1.6, ease: "easeInOut" }}
            />
            {AUTH_STOPS.map((stop, idx) => (
              <g key={`${stop.x}-${stop.y}`}>
                <motion.circle
                  cx={stop.x}
                  cy={stop.y}
                  r="11"
                  fill={idx === 2 ? "rgba(255,122,61,0.25)" : "rgba(127,230,179,0.25)"}
                  animate={{ scale: [1, 1.3, 1], opacity: [0.75, 0.25, 0.75] }}
                  transition={{ duration: 2.3, repeat: Infinity, delay: idx * 0.4 }}
                />
                <circle
                  cx={stop.x}
                  cy={stop.y}
                  r="5"
                  fill={idx === 2 ? "#ff7a3d" : "#7fe6b3"}
                />
              </g>
            ))}
          </svg>

          <FloatingCard
            duration={5.4}
            yOffset={6}
            className="absolute -right-3 -top-4 rounded-xl border border-white/25 bg-white/95 px-3.5 py-2 shadow-lg backdrop-blur-md"
          >
            <div className="flex items-center gap-2">
              <MapPin className="h-4 w-4 text-brand-600" aria-hidden="true" />
              <div>
                <p className="font-display text-xs font-semibold text-ink-900">Araku Valley</p>
                <p className="text-[11px] text-ink-400">Mountain Trail &amp; Views</p>
              </div>
            </div>
          </FloatingCard>

          <FloatingCard
            duration={6.1}
            yOffset={6}
            delay={0.5}
            className="absolute -bottom-4 left-4 rounded-xl border border-white/25 bg-white/95 px-3.5 py-2 shadow-lg backdrop-blur-md"
          >
            <div className="flex items-center gap-2">
              <Sparkles className="h-4 w-4 text-sunset-500" aria-hidden="true" />
              <div>
                <p className="font-display text-xs font-semibold text-ink-900">Jaipur</p>
                <p className="text-[11px] text-ink-400">Curated Heritage Stops</p>
              </div>
            </div>
          </FloatingCard>
        </div>

        <div className="mt-2">
          <h2 className="font-display text-3xl font-bold leading-tight tracking-tight text-white xl:text-4xl">
            Plan. Explore. Travel Smarter with AI.
          </h2>
          <p className="mt-3 max-w-md text-sm leading-relaxed text-brand-100/90">
            Sign in to unlock personalized day-by-day itineraries, Google Maps navigation, cognitive
            travel memory, and place-verified recommendations.
          </p>
        </div>
      </div>

      {/* Bottom feature badges */}
      <div className="relative z-10 grid grid-cols-2 gap-2.5">
        {FEATURE_BADGES.map((item) => {
          const Icon = item.icon;
          return (
            <div
              key={item.label}
              className="flex items-center gap-2.5 rounded-xl border border-white/15 bg-white/10 px-3 py-2.5 text-xs font-medium text-white backdrop-blur-sm"
            >
              <Icon className="h-4 w-4 shrink-0 text-brand-300" aria-hidden="true" />
              <span className="truncate">{item.label}</span>
            </div>
          );
        })}
      </div>
    </aside>
  );
}

export function AuthCardContainer({ children }: { children: ReactNode }) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 14 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.38, ease: [0.22, 1, 0.36, 1] }}
      className="w-full max-w-md rounded-2xl border border-ink-100 bg-white p-6 shadow-card dark:border-ink-700 dark:bg-ink-800/80 sm:p-8"
    >
      {children}
    </motion.div>
  );
}
