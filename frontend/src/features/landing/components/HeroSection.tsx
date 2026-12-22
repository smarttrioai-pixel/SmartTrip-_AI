"use client";

import { motion, useScroll, useTransform } from "framer-motion";
import { ArrowRight, Compass, MapPin, Route, Sparkles } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useRef } from "react";

import { useAuthStore } from "@/features/authentication/store/authStore";
import { FloatingCard } from "@/shared/components/motion/MotionPrimitives";
import { Button } from "@/shared/components/ui/button";

const ROUTE_PATH =
  "M 36 225 C 95 165, 130 190, 185 140 S 275 85, 345 55";

const ROUTE_STOPS = [
  { x: 36, y: 225, label: "Arrive" },
  { x: 185, y: 140, label: "Explore" },
  { x: 345, y: 55, label: "Discover" },
];

export function HeroSection() {
  const sectionRef = useRef<HTMLElement>(null);
  const user = useAuthStore((s) => s.user);
  const { scrollYProgress } = useScroll({
    target: sectionRef,
    offset: ["start start", "end start"],
  });
  const bgY = useTransform(scrollYProgress, [0, 1], ["0%", "18%"]);

  return (
    <section
      id="home"
      ref={sectionRef}
      className="relative flex min-h-[92vh] items-center overflow-hidden bg-brand-900 pt-24 pb-16 sm:pt-28 sm:pb-24"
    >
      {/* Parallax landscape photography */}
      <motion.div style={{ y: bgY }} className="pointer-events-none absolute inset-0 scale-105">
        <Image
          src="/images/hero-landscape.jpg"
          alt="Scenic coastal mountains and ocean highway at sunrise"
          fill
          priority
          sizes="100vw"
          className="object-cover object-center"
        />
        <div className="absolute inset-0 bg-gradient-to-br from-brand-900/90 via-brand-900/75 to-ink-900/85" />
      </motion.div>

      {/* Subtle glowing atmospheric accents */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -left-24 top-24 h-80 w-80 rounded-full bg-brand-500/20 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none absolute -right-24 bottom-12 h-96 w-96 rounded-full bg-sunset-500/15 blur-3xl"
      />

      <div className="relative z-10 mx-auto grid max-w-7xl items-center gap-12 px-4 sm:px-6 lg:grid-cols-12 lg:px-8">
        {/* Left copy */}
        <motion.div
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
          className="lg:col-span-7"
        >
          <span className="inline-flex items-center gap-2 rounded-full border border-brand-300/30 bg-white/10 px-3.5 py-1.5 text-xs font-medium text-brand-100 backdrop-blur-sm">
            <Sparkles className="h-3.5 w-3.5 text-brand-300" aria-hidden="true" />
            Cognitive Travel Planning Platform
          </span>

          <h1 className="mt-6 font-display text-4xl font-bold leading-[1.1] tracking-tight text-white sm:text-5xl lg:text-6xl">
            Your Journey. Your Memories. Your{" "}
            <span className="bg-gradient-to-r from-brand-300 to-sunset-400 bg-clip-text text-transparent">
              Smart Travel Companion.
            </span>
          </h1>

          <p className="mt-5 max-w-2xl text-base leading-relaxed text-brand-100/90 sm:text-lg">
            Discover smarter ways to travel with AI-powered personalized itineraries, intelligent
            navigation and recommendations that understand your preferences.
          </p>

          <div className="mt-8 flex flex-wrap items-center gap-4">
            <Link href={user ? "/trip-planner" : "/signup"}>
              <motion.div whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}>
                <Button size="lg" className="gap-2 shadow-lg shadow-brand-900/40">
                  Start Planning
                  <ArrowRight className="h-4 w-4" aria-hidden="true" />
                </Button>
              </motion.div>
            </Link>

            <a href="#features">
              <motion.div whileHover={{ scale: 1.02 }} whileTap={{ scale: 0.98 }}>
                <Button
                  variant="outline"
                  size="lg"
                  className="border-white/30 bg-white/10 text-white backdrop-blur-sm hover:bg-white/20"
                >
                  Explore Features
                </Button>
              </motion.div>
            </a>
          </div>

          <div className="mt-10 flex flex-wrap items-center gap-x-6 gap-y-2 text-xs font-medium text-brand-100/80 sm:text-sm">
            <span className="inline-flex items-center gap-1.5">
              <MapPin className="h-4 w-4 text-brand-300" aria-hidden="true" />
              Google Places &amp; Maps Integration
            </span>
            <span className="inline-flex items-center gap-1.5">
              <Route className="h-4 w-4 text-brand-300" aria-hidden="true" />
              Availability &amp; Hours Validation
            </span>
            <span className="inline-flex items-center gap-1.5">
              <Compass className="h-4 w-4 text-sunset-400" aria-hidden="true" />
              SCIF &amp; ReMAP Intelligence
            </span>
          </div>
        </motion.div>

        {/* Right visual canvas: animated route + floating destination cards */}
        <motion.div
          initial={{ opacity: 0, scale: 0.96 }}
          animate={{ opacity: 1, scale: 1 }}
          transition={{ duration: 0.7, delay: 0.15, ease: [0.22, 1, 0.36, 1] }}
          className="relative hidden lg:col-span-5 lg:block"
        >
          <div className="relative h-[420px] w-full rounded-2xl border border-white/15 bg-white/10 p-6 shadow-2xl backdrop-blur-md">
            <div className="flex items-center justify-between text-xs text-brand-100/85">
              <span className="font-medium uppercase tracking-wider">Sample Route Preview</span>
              <span className="rounded-full bg-brand-500/25 px-2.5 py-0.5 text-brand-100">
                Multi-Stop Plan
              </span>
            </div>

            <svg
              viewBox="0 0 380 265"
              className="mt-3 h-60 w-full"
              fill="none"
              aria-hidden="true"
            >
              <path
                d={ROUTE_PATH}
                stroke="rgba(255,255,255,0.2)"
                strokeWidth="3"
                strokeDasharray="6 8"
              />
              <motion.path
                d={ROUTE_PATH}
                stroke="#7fe6b3"
                strokeWidth="3"
                strokeLinecap="round"
                initial={{ pathLength: 0 }}
                animate={{ pathLength: 1 }}
                transition={{ duration: 1.8, ease: "easeInOut", delay: 0.35 }}
              />
              {ROUTE_STOPS.map((stop, idx) => (
                <g key={stop.label}>
                  <motion.circle
                    cx={stop.x}
                    cy={stop.y}
                    r="14"
                    fill={idx === 2 ? "rgba(255,122,61,0.22)" : "rgba(127,230,179,0.22)"}
                    animate={{ scale: [1, 1.35, 1], opacity: [0.7, 0.2, 0.7] }}
                    transition={{
                      duration: 2.4,
                      repeat: Infinity,
                      delay: idx * 0.45,
                      ease: "easeInOut",
                    }}
                  />
                  <circle
                    cx={stop.x}
                    cy={stop.y}
                    r="6"
                    fill={idx === 2 ? "#ff7a3d" : "#7fe6b3"}
                  />
                </g>
              ))}
            </svg>

            {/* Floating destination cards */}
            <FloatingCard
              duration={5.5}
              yOffset={8}
              className="absolute -left-6 top-16 w-56 rounded-2xl border border-white/20 bg-white/95 p-3.5 shadow-xl backdrop-blur-md dark:bg-ink-900/95"
            >
              <div className="flex items-center gap-3">
                <div className="relative h-12 w-12 shrink-0 overflow-hidden rounded-xl">
                  <Image
                    src="/images/dest-vizag.jpg"
                    alt="Visakhapatnam coastline"
                    fill
                    sizes="48px"
                    className="object-cover"
                  />
                </div>
                <div className="min-w-0">
                  <p className="truncate font-display text-sm font-semibold text-ink-900 dark:text-white">
                    Visakhapatnam
                  </p>
                  <p className="truncate text-xs text-ink-400">Coastal &amp; Heritage Route</p>
                </div>
              </div>
            </FloatingCard>

            <FloatingCard
              duration={6.2}
              yOffset={10}
              delay={0.6}
              className="absolute -right-4 bottom-8 w-60 rounded-2xl border border-white/20 bg-white/95 p-3.5 shadow-xl backdrop-blur-md dark:bg-ink-900/95"
            >
              <div className="flex items-center gap-3">
                <div className="relative h-12 w-12 shrink-0 overflow-hidden rounded-xl">
                  <Image
                    src="/images/dest-kyoto.jpg"
                    alt="Kyoto temple district"
                    fill
                    sizes="48px"
                    className="object-cover"
                  />
                </div>
                <div className="min-w-0">
                  <p className="truncate font-display text-sm font-semibold text-ink-900 dark:text-white">
                    Kyoto
                  </p>
                  <p className="truncate text-xs text-ink-400">Opening-Hours Aligned</p>
                </div>
              </div>
            </FloatingCard>

            <div className="mt-2 flex items-center justify-between rounded-xl bg-white/10 px-4 py-2.5 text-xs text-white/90">
              <span>SCIF Context + ReMAP Pipeline</span>
              <span className="font-medium text-brand-300">Ready to plan</span>
            </div>
          </div>
        </motion.div>
      </div>
    </section>
  );
}
