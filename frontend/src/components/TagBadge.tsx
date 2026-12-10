const TAG_COLORS: Record<string, string> = {
  AC_COOLING: "bg-sky-500/20 text-sky-300",
  CLEANLINESS: "bg-lime-500/20 text-lime-300",
  RASH_DRIVING: "bg-red-500/20 text-red-300",
  STAFF_BEHAVIOR: "bg-orange-500/20 text-orange-300",
  LATE_ARRIVAL: "bg-amber-500/20 text-amber-300",
  LOST_LUGGAGE: "bg-purple-500/20 text-purple-300",
  OVERCHARGING: "bg-pink-500/20 text-pink-300",
  BOARDING_ISSUE: "bg-cyan-500/20 text-cyan-300",
};

export default function TagBadge({ tag }: { tag: string }) {
  return (
    <span className={`inline-block rounded-full px-2 py-0.5 text-xs font-medium ${TAG_COLORS[tag] || "bg-slate-700 text-slate-300"}`}>
      {tag.replace(/_/g, " ")}
    </span>
  );
}
