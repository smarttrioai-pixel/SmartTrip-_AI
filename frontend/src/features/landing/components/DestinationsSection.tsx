"use client";

import { ArrowUpRight, MapPin } from "lucide-react";
import Image from "next/image";
import Link from "next/link";

import { FadeInSection, StaggerContainer, StaggerItem } from "@/shared/components/motion/MotionPrimitives";

const DESTINATIONS = [
  {
    name: "Visakhapatnam",
    region: "Andhra Pradesh, India",
    image: "/images/dest-vizag.jpg",
    description:
      "Golden Bay of Bengal beaches, hilltop coastal viewpoints, maritime museums, and seaside dining.",
  },
  {
    name: "Araku Valley",
    region: "Eastern Ghats, India",
    image: "/images/dest-araku.jpg",
    description:
      "Misty mountain valleys, organic coffee plantations, scenic ghat roads, and ancient limestone caves.",
  },
  {
    name: "Jaipur",
    region: "Rajasthan, India",
    image: "/images/dest-jaipur.jpg",
    description:
      "Hilltop sandstone forts, royal courtyard palaces, vibrant bazaars, and rich Rajput heritage.",
  },
  {
    name: "Goa",
    region: "Western Coast, India",
    image: "/images/dest-goa.jpg",
    description:
      "Palm-fringed shores, historic Portuguese quarters, coastal forts, and relaxed sunset cafes.",
  },
  {
    name: "Kyoto",
    region: "Kansai, Japan",
    image: "/images/dest-kyoto.jpg",
    description:
      "Timber temples, tranquil zen gardens, lantern-lit alleys, and centuries-old cultural districts.",
  },
  {
    name: "Bali",
    region: "Indonesia",
    image: "/images/dest-bali.jpg",
    description:
      "Emerald terraced hills, ocean cliff temples, artisan villages, and restorative tropical escapes.",
  },
];

export function DestinationsSection() {
  return (
    <section id="destinations" className="scroll-mt-20 bg-ink-50/70 py-20 dark:bg-ink-900 sm:py-24">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <FadeInSection className="flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
          <div className="max-w-2xl">
            <span className="text-xs font-semibold uppercase tracking-widest text-brand-600 dark:text-brand-300">
              Explore Destinations
            </span>
            <h2 className="mt-3 font-display text-3xl font-bold tracking-tight text-ink-900 dark:text-white sm:text-4xl">
              Curated inspiration for every kind of traveler
            </h2>
            <p className="mt-3 text-base text-ink-400">
              Pick a destination to start building a custom route matched to your schedule and
              preferences.
            </p>
          </div>
          <Link
            href="/trip-planner"
            className="inline-flex items-center gap-1.5 text-sm font-semibold text-brand-600 hover:text-brand-700 dark:text-brand-300"
          >
            Plan any destination
            <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
          </Link>
        </FadeInSection>

        <StaggerContainer className="mt-12 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {DESTINATIONS.map((dest) => (
            <StaggerItem key={dest.name}>
              <article className="group flex h-full flex-col overflow-hidden rounded-2xl border border-ink-100 bg-white shadow-card transition-shadow hover:shadow-xl dark:border-ink-700 dark:bg-ink-800/80">
                <div className="relative aspect-[4/3] w-full overflow-hidden bg-ink-100 dark:bg-ink-800">
                  <Image
                    src={dest.image}
                    alt={`${dest.name} travel destination`}
                    fill
                    loading="lazy"
                    sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
                    className="object-cover transition-transform duration-500 ease-out group-hover:scale-105"
                  />
                  <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-ink-900/60 via-transparent to-transparent" />
                  <span className="absolute bottom-3 left-3 inline-flex items-center gap-1 rounded-full bg-white/90 px-2.5 py-1 text-xs font-medium text-ink-900 backdrop-blur-sm">
                    <MapPin className="h-3.5 w-3.5 text-brand-600" aria-hidden="true" />
                    {dest.region}
                  </span>
                </div>

                <div className="flex flex-1 flex-col justify-between p-5">
                  <div>
                    <h3 className="font-display text-xl font-semibold text-ink-900 dark:text-white">
                      {dest.name}
                    </h3>
                    <p className="mt-2 text-sm leading-relaxed text-ink-400">
                      {dest.description}
                    </p>
                  </div>

                  <div className="mt-5 pt-2">
                    <Link
                      href={`/trip-planner?destination=${encodeURIComponent(dest.name)}`}
                      className="inline-flex items-center gap-1.5 rounded-xl bg-brand-50 px-4 py-2 text-sm font-medium text-brand-700 transition-colors hover:bg-brand-500 hover:text-white dark:bg-brand-900/40 dark:text-brand-300 dark:hover:bg-brand-500 dark:hover:text-white"
                    >
                      Explore
                      <ArrowUpRight className="h-4 w-4" aria-hidden="true" />
                    </Link>
                  </div>
                </div>
              </article>
            </StaggerItem>
          ))}
        </StaggerContainer>
      </div>
    </section>
  );
}
