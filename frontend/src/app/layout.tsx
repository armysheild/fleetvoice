import type { Metadata } from "next";
import { Inter, IBM_Plex_Mono, Noto_Sans_Devanagari, Space_Grotesk } from "next/font/google";
import AppShell from "@/components/AppShell";
import "./globals.css";

const inter = Inter({ subsets: ["latin"], variable: "--font-inter" });
const spaceGrotesk = Space_Grotesk({ subsets: ["latin"], variable: "--font-display" });
const plexMono = IBM_Plex_Mono({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--font-plex-mono" });
const devanagari = Noto_Sans_Devanagari({ subsets: ["devanagari"], variable: "--font-devanagari" });

export const metadata: Metadata = {
  title: "FleetVoice AI — Fleet Feedback Operations",
  description: "Post-journey AI voice feedback platform for intercity bus fleets",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className={`${inter.variable} ${spaceGrotesk.variable} ${plexMono.variable} ${devanagari.variable}`}>
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
