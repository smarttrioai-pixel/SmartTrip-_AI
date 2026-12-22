"use client";

import { motion } from "framer-motion";
import { Brain, CalendarRange, Compass, GitBranch, Navigation, Sparkles } from "lucide-react";

import { FadeInSection, StaggerContainer, StaggerItem } from "@/shared/components/motion/MotionPrimitives";

const FEATURES = [
  {
    icon: CalendarRange,
    title: "AI Trip Planner",
    description:
      "Generate personalized day-by-day itineraries based on budget, interests, travel dates and preferences.",
    tag: "Itinerary Engine",
  },
  {
    icon: Navigation,
    title: "Smart Navigation",
    description:
      "Explore destinations and calculate routes with Google Maps integration.",
    tag: "Routing & Maps",
  },
  {
    icon: Sparkles,
    title: "Personalized Recommendations",
    description:
      "Recommendations improve through user preferences and feedback.",
    tag: "SCPM Learning",
  },
  {
    icon: Brain,
    title: "Cognitive Memory – SCIF",
    description:
      "Remember relevant preferences and adapt recommendations over time.",
    tag: "Memory Layer",
  },
  {
    icon: GitBranch,
    title: "Multi-Agent Planning – ReMAP",
    description:
      "Use specialized reasoning and planning workflows to improve itinerary quality.",
    tag: "Agent Workflow",
  },
  {
    icon: Compass,
    title: "Explore Mode",
    description:
      "Discover landmarks, attractions and useful information about places.",
    tag: "Visual Discovery",
  },
];

export function FeaturesSection() {
  return (
    <section id="features" className="scroll-mt-20 bg-ink-50/70 py-20 dark:bg-ink-900 sm:py-24">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <FadeInSection className="mx-auto max-w-2xl text-center">
          <span className="text-xs font-semibold uppercase tracking-widest text-brand-600 dark:text-brand-300">
            Platform Capabilities
          </span>
          <h2 className="mt-3 font-display text-3xl font-bold tracking-tight text-ink-900 dark:text-white sm:text-4xl">
            Intelligent tools built for real-world travel
          </h2>
          <p className="mt-3 text-base text-ink-400">
            From cognitive preference recall to multi-agent route assembly, every module works
            together around how you actually travel.
          </p>
        </FadeInSection>

        <StaggerContainer className="mt-14 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {FEATURES.map((feature) => {
            const Icon = feature.icon;
            return (
              <StaggerItem key={feature.title}>
                <motion.article
                  whileHover={{ y: -5 }}
                  transition={{ duration: 0.2, ease: "easeOut" }}
                  className="group flex h-full flex-col justify-between rounded-2xl border border-ink-100 bg-white p-6 shadow-card transition-shadow hover:border-brand-300 hover:shadow-lg dark:border-ink-700 dark:bg-ink-800/80 dark:hover:border-brand-500/60"
                >
                  <div>
                    <div className="flex items-center justify-between">
                      <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-brand-50 text-brand-600 transition-colors group-hover:bg-brand-500 group-hover:text-white dark:bg-brand-900/40 dark:text-brand-300">
                        <Icon className="h-6 w-6" aria-hidden="true" />
                      </div>
                      <span className="rounded-full bg-ink-50 px-2.5 py-1 text-[11px] font-medium text-ink-400 dark:bg-ink-900">
                        {feature.tag}
                      </span>
                    </div>

                    <h3 className="mt-5 font-display text-lg font-semibold text-ink-900 dark:text-white">
                      {feature.title}
                    </h3>
                    <p className="mt-2.5 text-sm leading-relaxed text-ink-400">
                      {feature.description}
                    </p>
                  </div>
                </motion.article>
              </StaggerItem>
            );
          })}
        </StaggerContainer>
      </div>
    </section>
  );
}
