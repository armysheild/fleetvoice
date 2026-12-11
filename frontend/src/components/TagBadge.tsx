const TAG_COLORS: Record<string, string> = {
  AC_COOLING: "border-sky-200 bg-sky-50 text-sky-700",
  CLEANLINESS: "border-lime-200 bg-lime-50 text-lime-700",
  RASH_DRIVING: "border-red-200 bg-red-50 text-red-700",
  STAFF_BEHAVIOR: "border-orange-200 bg-orange-50 text-orange-700",
  LATE_ARRIVAL: "border-amber-200 bg-amber-50 text-amber-700",
  LOST_LUGGAGE: "border-purple-200 bg-purple-50 text-purple-700",
  OVERCHARGING: "border-pink-200 bg-pink-50 text-pink-700",
  BOARDING_ISSUE: "border-cyan-200 bg-cyan-50 text-cyan-700",
};

export default function TagBadge({ tag }: { tag: string }) {
  return (
    <span className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[9px] font-semibold uppercase tracking-[0.07em] ${TAG_COLORS[tag] || "border-slate-200 bg-slate-100 text-slate-600"}`}>
      {tag.replace(/_/g, " ")}
    </span>
  );
}
