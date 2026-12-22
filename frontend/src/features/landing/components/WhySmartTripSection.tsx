"use client";

import {
  CheckCircle2,
  Clock,
  Compass,
  ShieldCheck,
  Sparkles,
  Wallet,
} from "lucide-react";

import { FadeInSection, StaggerContainer, StaggerItem } from "@/shared/components/motion/MotionPrimitives";

const PILLARS = [
  {
    icon: Sparkles,
    title: "Personalized planning",
    description: "Itineraries shaped around your travel pace, interests, and group style.",
  },
  {
    icon: Wallet,
    title: "Budget-conscious recommendations",
    description: "Activities and dining curated to respect your target trip budget.",
  },
  {
    icon: ShieldCheck,
    title: "Real-place verification",
    description: "Attractions and restaurants resolved against real Google Places records.",
  },
  {
    icon: Clock,
    title: "Opening-hours validation",
    description: "Time slots checked against real operating windows before finalizing a day.",
  },
  {
    icon: Compass,
    title: "Context-aware suggestions",
    description: "Weather, geographic proximity, and trip duration factored into scheduling.",
  },
  {
    icon: CheckCircle2,
    title: "Adaptive itineraries",
    description: "Refine any day conversationally in AI Chat or swap individual activities.",
  },
];

const ARCHITECTURE_LAYERS = [
  {
    name: "SCIF Cognitive Context",
    detail: "Captures travel intent, spatial constraints, temporal windows, and personal memory.",
  },
  {
    name: "ReMAP Planning Pipeline",
    detail: "Staged reasoning coordinates destination discovery, clustering, and schedule assembly.",
  },
  {
    name: "SCPM Feedback Learning",
    detail: "Learns from explicit likes and rejections to personalize recommendation ranking.",
  },
  {
    name: "Grounded Place & Route APIs",
    detail: "Combines Google Places, Google Maps & Routes, Open-Meteo weather, and Geoapify fallback.",
  },
];

export function WhySmartTripSection() {
  return (
    <section id="why-smarttrip" className="scroll-mt-20 bg-white py-20 dark:bg-ink-900 sm:py-24">
      <div className="mx-auto grid max-w-7xl items-center gap-12 px-4 sm:px-6 lg:grid-cols-12 lg:px-8">
        <FadeInSection className="lg:col-span-5">
          <span className="text-xs font-semibold uppercase tracking-widest text-brand-600 dark:text-brand-300">
            Why SmartTrip AI
          </span>
          <h2 className="mt-3 font-display text-3xl font-bold tracking-tight text-ink-900 dark:text-white sm:text-4xl">
            Grounded engineering, not generic travel text
          </h2>
          <p className="mt-4 text-base leading-relaxed text-ink-400">
            SmartTrip AI connects cognitive memory, multi-agent planning, and real geospatial data so
            your itinerary makes sense on a map and a clock.
          </p>

          <div className="mt-8 space-y-3 rounded-2xl border border-ink-100 bg-ink-50/80 p-5 dark:border-ink-700 dark:bg-ink-800/60">
            <p className="text-xs font-semibold uppercase tracking-wider text-ink-400">
              Platform Architecture
            </p>
            {ARCHITECTURE_LAYERS.map((layer) => (
              <div
                key={layer.name}
                className="rounded-xl border border-ink-100 bg-white px-4 py-3 dark:border-ink-700 dark:bg-ink-900/70"
              >
                <p className="font-display text-sm font-semibold text-ink-900 dark:text-white">
                  {layer.name}
                </p>
                <p className="mt-0.5 text-xs leading-relaxed text-ink-400">{layer.detail}</p>
              </div>
            ))}
          </div>
        </FadeInSection>

        <StaggerContainer className="grid gap-5 sm:grid-cols-2 lg:col-span-7">
          {PILLARS.map((pillar) => {
            const Icon = pillar.icon;
            return (
              <StaggerItem key={pillar.title}>
                <div className="flex h-full flex-col rounded-2xl border border-ink-100 bg-white p-5 shadow-sm transition-colors hover:border-brand-300 dark:border-ink-700 dark:bg-ink-800/60">
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand-50 text-brand-600 dark:bg-brand-900/40 dark:text-brand-300">
                    <Icon className="h-5 w-5" aria-hidden="true" />
                  </div>
                  <h3 className="mt-4 font-display text-base font-semibold text-ink-900 dark:text-white">
                    {pillar.title}
                  </h3>
                  <p className="mt-1.5 text-sm leading-relaxed text-ink-400">
                    {pillar.description}
                  </p>
                </div>
              </StaggerItem>
            );
          })}
        </StaggerContainer>
      </div>
    </section>
  );
}
