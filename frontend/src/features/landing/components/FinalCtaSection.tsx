"use client";

import { motion } from "framer-motion";
import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { FadeInSection } from "@/shared/components/motion/MotionPrimitives";
import { Button } from "@/shared/components/ui/button";

export function FinalCtaSection() {
  return (
    <section className="bg-white px-4 py-20 dark:bg-ink-900 sm:px-6 lg:px-8">
      <FadeInSection className="mx-auto max-w-6xl">
        <div className="animate-gradient-drift relative overflow-hidden rounded-2xl bg-gradient-to-br from-brand-900 via-brand-700 to-brand-900 px-6 py-14 text-center shadow-xl sm:px-12 sm:py-20">
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -left-16 -top-16 h-64 w-64 rounded-full bg-brand-300/20 blur-3xl"
          />
          <div
            aria-hidden="true"
            className="pointer-events-none absolute -bottom-16 -right-16 h-64 w-64 rounded-full bg-sunset-500/20 blur-3xl"
          />

          <div className="relative z-10 mx-auto max-w-2xl">
            <h2 className="font-display text-3xl font-bold tracking-tight text-white sm:text-4xl">
              Your Next Adventure Starts Here.
            </h2>
            <p className="mt-4 text-base leading-relaxed text-brand-100/90 sm:text-lg">
              Let SmartTrip AI help you discover places, plan journeys and create memorable
              experiences.
            </p>
            <div className="mt-8 flex justify-center">
              <Link href="/signup">
                <motion.div whileHover={{ scale: 1.03 }} whileTap={{ scale: 0.98 }}>
                  <Button
                    size="lg"
                    className="gap-2 bg-white text-brand-900 shadow-lg hover:bg-brand-50"
                  >
                    Create Your Free Account
                    <ArrowRight className="h-4 w-4" aria-hidden="true" />
                  </Button>
                </motion.div>
              </Link>
            </div>
          </div>
        </div>
      </FadeInSection>
    </section>
  );
}
