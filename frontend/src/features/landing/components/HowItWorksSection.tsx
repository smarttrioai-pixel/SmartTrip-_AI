"use client";

import { motion } from "framer-motion";
import { Cpu, MapPinned, SlidersHorizontal, Sparkles } from "lucide-react";

import { FadeInSection, StaggerContainer, StaggerItem } from "@/shared/components/motion/MotionPrimitives";

const STEPS = [
  {
    step: "01",
    icon: SlidersHorizontal,
    title: "Share your travel preferences",
    description:
      "Choose your destination, travel dates, budget comfort, pace, and interests in seconds.",
  },
  {
    step: "02",
    icon: Cpu,
    title: "Let AI understand your needs",
    description:
      "Cognitive memory and multi-agent reasoning weigh your preferences, past feedback, and trip constraints.",
  },
  {
    step: "03",
    icon: MapPinned,
    title: "Discover verified places and activities",
    description:
      "Real attractions, restaurants, coordinates, and opening windows are checked and clustered geographically.",
  },
  {
    step: "04",
    icon: Sparkles,
    title: "Enjoy your personalized itinerary",
    description:
      "Follow a practical day-by-day schedule with maps, AI chat adjustments, and your travel diary.",
  },
];

export function HowItWorksSection() {
  return (
    <section id="how-it-works" className="scroll-mt-20 bg-white py-20 dark:bg-ink-900 sm:py-24">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <FadeInSection className="mx-auto max-w-2xl text-center">
          <span className="text-xs font-semibold uppercase tracking-widest text-brand-600 dark:text-brand-300">
            How It Works
          </span>
          <h2 className="mt-3 font-display text-3xl font-bold tracking-tight text-ink-900 dark:text-white sm:text-4xl">
            From idea to structured itinerary in four steps
          </h2>
          <p className="mt-3 text-base text-ink-400">
            Built to turn open-ended travel goals into realistic, time-aware daily plans.
          </p>
        </FadeInSection>

        <div className="relative mt-16">
          {/* Connecting line on desktop */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute left-12 right-12 top-8 hidden h-0.5 overflow-hidden bg-ink-100 dark:bg-ink-700 lg:block"
          >
            <motion.div
              initial={{ scaleX: 0 }}
              whileInView={{ scaleX: 1 }}
              viewport={{ once: true, amount: 0.4 }}
              transition={{ duration: 0.9, ease: "easeInOut" }}
              style={{ transformOrigin: "left" }}
              className="h-full w-full bg-gradient-to-r from-brand-500 via-brand-300 to-sunset-500"
            />
          </div>

          <StaggerContainer className="grid gap-8 sm:grid-cols-2 lg:grid-cols-4">
            {STEPS.map((item) => {
              const Icon = item.icon;
              return (
                <StaggerItem key={item.step}>
                  <div className="relative flex flex-col items-start rounded-2xl border border-ink-100 bg-white p-6 shadow-sm dark:border-ink-700 dark:bg-ink-800/60 lg:border-transparent lg:bg-transparent lg:p-2 lg:shadow-none dark:lg:bg-transparent">
                    <div className="relative z-10 flex h-16 w-16 items-center justify-center rounded-2xl border border-brand-100 bg-brand-50 text-brand-600 shadow-sm dark:border-brand-800 dark:bg-brand-900/40 dark:text-brand-300">
                      <Icon className="h-7 w-7" aria-hidden="true" />
                      <span className="absolute -right-2 -top-2 flex h-6 w-6 items-center justify-center rounded-full bg-brand-500 text-[11px] font-bold text-white">
                        {item.step}
                      </span>
                    </div>

                    <h3 className="mt-5 font-display text-lg font-semibold text-ink-900 dark:text-white">
                      {item.title}
                    </h3>
                    <p className="mt-2 text-sm leading-relaxed text-ink-400">
                      {item.description}
                    </p>
                  </div>
                </StaggerItem>
              );
            })}
          </StaggerContainer>
        </div>
      </div>
    </section>
  );
}
