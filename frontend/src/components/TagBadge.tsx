const TAG_COLORS: Record<string, string> = {
  AC_COOLING: "border-sky-400/30 bg-sky-400/10 text-sky-200",
  CLEANLINESS: "border-lime-400/30 bg-lime-400/10 text-lime-200",
  RASH_DRIVING: "border-red-400/35 bg-red-400/12 text-red-200",
  STAFF_BEHAVIOR: "border-orange-400/30 bg-orange-400/10 text-orange-200",
  LATE_ARRIVAL: "border-amber-400/30 bg-amber-400/10 text-amber-200",
  LOST_LUGGAGE: "border-purple-400/30 bg-purple-400/10 text-purple-200",
  OVERCHARGING: "border-pink-400/30 bg-pink-400/10 text-pink-200",
  BOARDING_ISSUE: "border-cyan-400/30 bg-cyan-400/10 text-cyan-200",
};

export default function TagBadge({ tag }: { tag: string }) {
  return (
    <span className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-[0.07em] ${TAG_COLORS[tag] || "border-slate-600 bg-slate-800 text-slate-300"}`}>
      {tag.replace(/_/g, " ")}
    </span>
  );
}
