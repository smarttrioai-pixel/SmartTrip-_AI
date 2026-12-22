import type { Metadata } from "next";

import { DestinationsSection } from "@/features/landing/components/DestinationsSection";
import { FeaturesSection } from "@/features/landing/components/FeaturesSection";
import { FinalCtaSection } from "@/features/landing/components/FinalCtaSection";
import { HeroSection } from "@/features/landing/components/HeroSection";
import { HowItWorksSection } from "@/features/landing/components/HowItWorksSection";
import { LandingFooter } from "@/features/landing/components/LandingFooter";
import { LandingNavbar } from "@/features/landing/components/LandingNavbar";
import { WhySmartTripSection } from "@/features/landing/components/WhySmartTripSection";

export const metadata: Metadata = {
  title: "SmartTrip AI — Intelligent Personalized Travel Planning",
  description:
    "Discover smarter ways to travel with AI-powered personalized itineraries, intelligent navigation, cognitive memory, and verified place recommendations.",
};

export default function LandingPage() {
  return (
    <div className="min-h-screen bg-white text-ink-900 dark:bg-ink-900 dark:text-white">
      <LandingNavbar />
      <main>
        <HeroSection />
        <FeaturesSection />
        <HowItWorksSection />
        <DestinationsSection />
        <WhySmartTripSection />
        <FinalCtaSection />
      </main>
      <LandingFooter />
    </div>
  );
}
