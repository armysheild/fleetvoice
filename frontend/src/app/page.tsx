import Link from "next/link";

const steps = [
  {
    title: "Upload the trip manifest",
    text: "Import bus, route, driver, passenger, language and arrival-time data from CSV. Duplicate passengers and repeat uploads are safely deduplicated.",
  },
  {
    title: "FleetVoice contacts passengers",
    text: "WhatsApp-first feedback is available, while AI voice calls reach passengers after the journey inside the compliant calling window.",
  },
  {
    title: "AI understands the review",
    text: "Speech-to-text, a Gemini voice agent and structured extraction turn conversations into ratings, sentiment, issue tags, summaries and urgency.",
  },
  {
    title: "Operations act immediately",
    text: "Urgent complaints trigger escalation, while dashboards rank drivers, buses, routes and recurring problems across the fleet.",
  },
];

const packs = [
  { name: "Trial", minutes: "50 min", price: "Free", note: "Validate the workflow before paying" },
  { name: "Starter", minutes: "500 min", price: "₹1,600", note: "Best for a focused pilot" },
  { name: "Growth", minutes: "2,500 min", price: "₹8,000", note: "For regular fleet operations" },
  { name: "Enterprise", minutes: "10,000 min", price: "₹32,000", note: "High-volume prepaid pack" },
];

const capabilities = [
  "Natural voice conversations in Indian languages",
  "Passenger rating, sentiment and issue extraction",
  "Driver, bus and route leaderboards",
  "Urgent complaint escalation with retry backup",
  "Private signed recordings and searchable transcripts",
  "WhatsApp-first feedback with voice fallback",
  "Retry handling for unanswered and short calls",
  "TRAI calling-window aware outbound scheduling",
];

export default function LandingPage() {
  return (
    <main className="min-h-screen overflow-hidden bg-slate-950 text-white">
      <section className="relative isolate px-6 py-6 lg:px-10">
        <div className="absolute inset-0 -z-10 bg-[radial-gradient(circle_at_top_left,rgba(16,185,129,0.22),transparent_34%),radial-gradient(circle_at_80%_20%,rgba(59,130,246,0.16),transparent_32%),linear-gradient(180deg,#020617_0%,#0f172a_100%)]" />
        <div className="mx-auto flex max-w-7xl items-center justify-between">
          <div>
            <div className="text-xl font-bold tracking-tight">FleetVoice AI</div>
            <div className="text-xs text-emerald-300">Post-journey feedback operations</div>
          </div>
          <div className="flex items-center gap-3 text-sm">
            <a href="#pricing" className="hidden text-slate-300 hover:text-white sm:block">Pricing</a>
            <a href="#how-it-works" className="hidden text-slate-300 hover:text-white sm:block">How it works</a>
            <Link href="/overview" className="hidden text-slate-300 hover:text-white sm:block">Dashboard</Link>
            <Link href="/login" className="rounded-lg border border-slate-700 px-4 py-2 text-slate-200 hover:border-emerald-500">Sign in</Link>
          </div>
        </div>

        <div className="mx-auto grid max-w-7xl gap-12 pb-20 pt-16 lg:grid-cols-[1.05fr_0.95fr] lg:items-center lg:pt-24">
          <div>
            <div className="mb-5 inline-flex rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 text-sm text-emerald-300">
              AI voice + WhatsApp feedback for intercity bus fleets
            </div>
            <h1 className="max-w-4xl text-5xl font-bold leading-[1.04] tracking-tight md:text-6xl">
              Know what every passenger experienced — before small issues become lost customers.
            </h1>
            <p className="mt-6 max-w-2xl text-lg leading-8 text-slate-300">
              FleetVoice automatically contacts passengers after their journey, conducts natural feedback conversations, extracts operational issues, escalates urgent complaints, and turns thousands of voices into clear fleet-quality intelligence.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <Link href="/login" className="rounded-xl bg-emerald-500 px-6 py-3 text-center font-semibold text-slate-950 hover:bg-emerald-400">
                Start with 50 free minutes
              </Link>
              <a href="#pricing" className="rounded-xl border border-slate-700 px-6 py-3 text-center font-semibold text-white hover:border-emerald-500">
                View minute pricing
              </a>
            </div>
            <div className="mt-8 grid max-w-2xl grid-cols-3 gap-3 text-center sm:text-left">
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="text-2xl font-bold text-emerald-300">₹3.20</div>
                <div className="mt-1 text-xs text-slate-400">per connected minute</div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="text-2xl font-bold text-emerald-300">30 sec</div>
                <div className="mt-1 text-xs text-slate-400">minimum answered-call pulse</div>
              </div>
              <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="text-2xl font-bold text-emerald-300">₹0</div>
                <div className="mt-1 text-xs text-slate-400">for unanswered calls</div>
              </div>
            </div>
          </div>

          <div className="rounded-3xl border border-slate-800 bg-slate-900/70 p-5 shadow-2xl shadow-emerald-950/30">
            <div className="mb-4 flex items-center justify-between border-b border-slate-800 pb-4">
              <div>
                <div className="font-semibold">Live operations intelligence</div>
                <div className="text-xs text-slate-500">Example fleet feedback view</div>
              </div>
              <div className="rounded-full bg-emerald-500/10 px-3 py-1 text-xs text-emerald-300">2 urgent</div>
            </div>
            <div className="grid grid-cols-3 gap-3">
              {[
                ["Pickup rate", "62%"],
                ["Fleet rating", "4.1★"],
                ["Reviews", "1,284"],
              ].map(([label, value]) => (
                <div key={label} className="rounded-xl bg-slate-950 p-4">
                  <div className="text-xs text-slate-500">{label}</div>
                  <div className="mt-1 text-xl font-bold">{value}</div>
                </div>
              ))}
            </div>
            <div className="mt-4 space-y-3">
              {[
                ["AC not cooling", "34 reports", "bg-red-500", "w-[82%]"],
                ["Late arrival", "27 reports", "bg-orange-500", "w-[64%]"],
                ["Cleanliness", "18 reports", "bg-yellow-500", "w-[43%]"],
                ["Driver behavior", "9 reports", "bg-blue-500", "w-[24%]"],
              ].map(([label, count, color, width]) => (
                <div key={label} className="rounded-xl bg-slate-950 p-4">
                  <div className="flex justify-between text-sm"><span>{label}</span><span className="text-slate-500">{count}</span></div>
                  <div className="mt-3 h-2 rounded-full bg-slate-800"><div className={`h-2 rounded-full ${color} ${width}`} /></div>
                </div>
              ))}
            </div>
            <div className="mt-4 rounded-xl border border-red-900/60 bg-red-950/30 p-4">
              <div className="text-sm font-semibold text-red-300">Urgent escalation</div>
              <div className="mt-1 text-sm text-slate-300">Passenger reported unsafe driving on Pune–Nagpur route. Webhook and SMS backup were triggered.</div>
            </div>
          </div>
        </div>
      </section>

      <section id="how-it-works" className="border-y border-slate-800 bg-slate-900/40 px-6 py-20 lg:px-10">
        <div className="mx-auto max-w-7xl">
          <div className="max-w-3xl">
            <div className="text-sm font-semibold uppercase tracking-wide text-emerald-300">How it works</div>
            <h2 className="mt-3 text-3xl font-bold md:text-4xl">From passenger manifest to operational action in one automated loop.</h2>
          </div>
          <div className="mt-10 grid gap-5 md:grid-cols-2 lg:grid-cols-4">
            {steps.map((step, index) => (
              <div key={step.title} className="rounded-2xl border border-slate-800 bg-slate-950 p-6">
                <div className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-500/10 font-bold text-emerald-300">{index + 1}</div>
                <h3 className="mt-5 font-semibold">{step.title}</h3>
                <p className="mt-3 text-sm leading-6 text-slate-400">{step.text}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="px-6 py-20 lg:px-10">
        <div className="mx-auto grid max-w-7xl gap-10 lg:grid-cols-2 lg:items-center">
          <div>
            <div className="text-sm font-semibold uppercase tracking-wide text-emerald-300">Built for fleet operations</div>
            <h2 className="mt-3 text-3xl font-bold md:text-4xl">Not just calls — a complete feedback operating system.</h2>
            <p className="mt-5 leading-7 text-slate-300">
              FleetVoice is designed for service feedback after real journeys. It protects passenger data, keeps recordings private, prevents duplicate outreach, respects calling windows, and isolates every fleet tenant’s data.
            </p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {capabilities.map((item) => (
              <div key={item} className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 text-sm text-slate-300">
                <span className="mr-2 text-emerald-400">✓</span>{item}
              </div>
            ))}
          </div>
        </div>
      </section>

      <section id="pricing" className="border-y border-slate-800 bg-slate-900/40 px-6 py-20 lg:px-10">
        <div className="mx-auto max-w-7xl">
          <div className="grid gap-10 lg:grid-cols-[0.9fr_1.1fr] lg:items-end">
            <div>
              <div className="text-sm font-semibold uppercase tracking-wide text-emerald-300">Transparent pricing</div>
              <h2 className="mt-3 text-3xl font-bold md:text-4xl">₹3.20 per connected minute. No charge for unanswered calls.</h2>
              <p className="mt-5 leading-7 text-slate-300">
                FleetVoice uses prepaid minute packs, so you control spend before scaling. Billing uses a 30-second minimum per answered call, and prepaid credits never expire. GST and payment-gateway charges may apply.
              </p>
            </div>
            <div className="rounded-2xl border border-emerald-800/60 bg-emerald-950/20 p-5 text-sm leading-6 text-emerald-100">
              <span className="font-semibold text-emerald-300">Pilot recommendation:</span> start with 20–50 passengers, verify pickup and call quality, then scale to 100 and 1,000 passengers. For many fleets, a fixed ₹4,999 pilot is easier to approve than per-minute procurement.
            </div>
          </div>
          <div className="mt-10 grid gap-5 md:grid-cols-2 lg:grid-cols-4">
            {packs.map((pack) => (
              <div key={pack.name} className="rounded-2xl border border-slate-800 bg-slate-950 p-6">
                <div className="font-semibold text-slate-300">{pack.name}</div>
                <div className="mt-4 text-3xl font-bold">{pack.price}</div>
                <div className="mt-1 text-sm text-emerald-300">{pack.minutes}</div>
                <p className="mt-4 min-h-10 text-sm text-slate-500">{pack.note}</p>
                <Link href="/login" className="mt-5 block rounded-lg border border-slate-700 px-4 py-2 text-center text-sm font-semibold hover:border-emerald-500">
                  {pack.name === "Trial" ? "Start free" : "Buy minutes"}
                </Link>
              </div>
            ))}
          </div>
          <div className="mt-8 grid gap-4 text-sm text-slate-400 md:grid-cols-3">
            <div className="rounded-xl bg-slate-950 p-4"><span className="text-white">Unanswered calls:</span> no connected-minute charge.</div>
            <div className="rounded-xl bg-slate-950 p-4"><span className="text-white">Short answers:</span> minimum 30-second billing pulse.</div>
            <div className="rounded-xl bg-slate-950 p-4"><span className="text-white">Prepaid control:</span> dialing pauses when the balance is exhausted.</div>
          </div>
        </div>
      </section>

      <section className="px-6 py-20 lg:px-10">
        <div className="mx-auto grid max-w-7xl gap-10 lg:grid-cols-2 lg:items-center">
          <div className="rounded-3xl border border-slate-800 bg-slate-900/60 p-8">
            <div className="text-sm font-semibold uppercase tracking-wide text-emerald-300">Responsible outreach</div>
            <h2 className="mt-3 text-3xl font-bold">Service feedback, not spam.</h2>
            <p className="mt-5 leading-7 text-slate-300">
              FleetVoice is intended for passengers with an existing service relationship. Campaigns should use accurate trip manifests, identify the fleet clearly, honor customer consent expectations, and avoid promotional calling.
            </p>
            <div className="mt-6 space-y-3 text-sm text-slate-300">
              <div><span className="text-emerald-400">✓</span> Calls scheduled inside the 09:00–21:00 IST service window</div>
              <div><span className="text-emerald-400">✓</span> Passenger recordings served through short-lived signed URLs</div>
              <div><span className="text-emerald-400">✓</span> Tenant-level data isolation and role-based access</div>
              <div><span className="text-emerald-400">✓</span> Retry caps and duplicate-passenger protection</div>
            </div>
          </div>
          <div>
            <div className="text-sm font-semibold uppercase tracking-wide text-emerald-300">Ready for a pilot?</div>
            <h2 className="mt-3 text-3xl font-bold md:text-4xl">Start small. Measure answer rates, feedback quality and operational savings. Then scale confidently.</h2>
            <p className="mt-5 leading-7 text-slate-300">
              Create an operator account, upload a manifest, configure caller IDs and run your first controlled feedback campaign. The free trial includes enough minutes to validate the complete loop.
            </p>
            <div className="mt-8 flex flex-col gap-3 sm:flex-row">
              <Link href="/login" className="rounded-xl bg-emerald-500 px-6 py-3 text-center font-semibold text-slate-950 hover:bg-emerald-400">Create free account</Link>
              <Link href="/overview" className="rounded-xl border border-slate-700 px-6 py-3 text-center font-semibold hover:border-emerald-500">Open dashboard</Link>
            </div>
          </div>
        </div>
      </section>

      <footer className="border-t border-slate-800 px-6 py-8 text-center text-xs text-slate-500 lg:px-10">
        FleetVoice AI · Automated post-journey voice feedback for intercity fleets · Use only for legitimate service feedback with appropriate passenger consent
      </footer>
    </main>
  );
}
