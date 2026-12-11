import Link from "next/link";
import VoiceSampleHero from "@/components/VoiceSampleHero";

const flow = [
  {
    id: "manifest.csv",
    title: "Manifest becomes a campaign",
    text: "Upload buses, routes, drivers, passenger languages and actual arrival times. Duplicates are blocked before anyone is called.",
    meta: "csv · dedupe · arrival +45m",
  },
  {
    id: "voice.stream",
    title: "A natural call starts",
    text: "Plivo connects the passenger while Saaras transcribes realtime speech and Bulbul replies in Hindi, Marathi, English or Hinglish.",
    meta: "barge-in · stereo recording",
  },
  {
    id: "extract.json",
    title: "Conversation becomes evidence",
    text: "Sarvam extracts rating, sentiment, issue tags, language and a concise operational summary from every completed call.",
    meta: "rating · tags · urgency",
  },
  {
    id: "ops.action",
    title: "Teams act before churn",
    text: "Unsafe driving, lost luggage and one-star reviews escalate instantly while fleet dashboards expose recurring patterns.",
    meta: "webhook · leaderboard · audit",
  },
];

const packs = [
  { name: "Trial", minutes: "50 minutes", price: "Free", caption: "Validate the complete loop" },
  { name: "Starter", minutes: "500 minutes", price: "₹1,600", caption: "Best for a focused pilot" },
  { name: "Growth", minutes: "2,500 minutes", price: "₹8,000", caption: "Regular fleet operations" },
  { name: "Enterprise", minutes: "10,000 minutes", price: "₹32,000", caption: "High-volume prepaid scale" },
];

const trustItems = [
  "TRAI-aware 09:00–21:00 IST calling window",
  "No connected-minute charge for unanswered calls",
  "Private recordings with expiring signed URLs",
  "Tenant isolation, roles and audit-ready call evidence",
  "Retry caps and duplicate-passenger protection",
  "WhatsApp-first mode with voice fallback",
];

export default function LandingPage() {
  return (
    <main className="landing-shell">
      <div className="announcement-bar">
        <span>new</span>
        <p>Realtime Hindi, Marathi and Hinglish feedback agents for Indian intercity fleets</p>
        <Link href="/demo">try live voice demo →</Link>
      </div>

      <header className="landing-nav">
        <Link href="/" className="brand-lockup" aria-label="FleetVoice home">
          <span className="brand-mark"><i /></span>
          <span>
            <strong>FleetVoice</strong>
            <small>voice operations ai</small>
          </span>
        </Link>
        <nav>
          <a href="#pipeline">pipeline</a>
          <a href="#intelligence">intelligence</a>
          <a href="#pricing">pricing</a>
          <Link href="/overview">dashboard</Link>
        </nav>
        <div className="nav-actions">
          <Link href="/login" className="login-link">login</Link>
          <Link href="/login" className="nav-cta">start free</Link>
        </div>
      </header>

      <section className="hero-grid blueprint-grid">
        <div className="hero-copy">
          <div className="section-index"><span>01</span><i /> voice ai <em>available on phone + whatsapp</em></div>
          <div className="price-ribbon">
            <span>₹3.20 / connected minute</span>
            <span>₹0 unanswered</span>
          </div>
          <h1>
            Hear every passenger.
            <span> Fix every journey.</span>
          </h1>
          <p className="hero-subtitle">
            FleetVoice calls passengers after real bus journeys, understands natural Indian-language feedback, extracts operational issues and escalates safety complaints before they become lost customers.
          </p>
          <div className="signal-flow" aria-hidden="true">
            <span className="active">passenger speech</span><i />
            <span>ai response</span><i />
            <span>structured tags</span><i />
            <span>operator action</span>
          </div>
          <div className="hero-actions">
            <Link href="/login" className="primary-action">start with 50 free minutes <span>→</span></Link>
            <Link href="/demo" className="secondary-action">hear the live demo</Link>
          </div>
        </div>
        <VoiceSampleHero />
      </section>

      <section className="evidence-strip">
        {[
          ["01", "passenger voice", "real conversation"],
          ["02", "structured evidence", "not raw recordings"],
          ["03", "instant escalation", "safety-first"],
          ["04", "fleet intelligence", "patterns at scale"],
        ].map(([num, title, sub]) => (
          <div key={num}>
            <span>{num}</span>
            <strong>{title}</strong>
            <small>{sub}</small>
          </div>
        ))}
      </section>

      <section id="pipeline" className="landing-section pipeline-section">
        <div className="section-heading">
          <div className="section-index"><span>02</span><i /> pipeline <em>manifest to action</em></div>
          <h2>One automated loop from bus arrival to operational decision.</h2>
        </div>
        <div className="pipeline-grid">
          {flow.map((item, index) => (
            <article key={item.id} className="pipeline-card">
              <div className="pipeline-topline"><span>/{item.id}</span><em>{item.meta}</em></div>
              <div className="pipeline-number">{String(index + 1).padStart(2, "0")}</div>
              <h3>{item.title}</h3>
              <p>{item.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section id="intelligence" className="landing-section intelligence-section">
        <div className="intelligence-copy">
          <div className="section-index"><span>03</span><i /> intelligence <em>voice becomes structure</em></div>
          <h2>Not a call recording archive. A fleet-quality intelligence system.</h2>
          <p>
            Every conversation becomes a searchable operational record: passenger sentiment, comfort, AC/cooling, cleanliness, staff behaviour, timeliness and safety signals — connected back to the exact bus, driver and route.
          </p>
        </div>
        <div className="terminal-card">
          <div className="terminal-header"><span /> fleetvoice/extraction</div>
          <pre>{`{
  "rating": 2,
  "sentiment": "NEGATIVE",
  "issue_tags": [
    "AC_COOLING",
    "RASH_DRIVING"
  ],
  "urgent_escalation": true,
  "language": "hi-IN",
  "summary": "Passenger reported weak AC and unsafe driving."
}`}</pre>
          <div className="webhook-line"><span>POST</span> operator escalation webhook · signed · retried</div>
        </div>
      </section>

      <section className="landing-section operator-section blueprint-grid">
        <div className="section-heading compact">
          <div className="section-index"><span>04</span><i /> operations <em>control tower</em></div>
          <h2>Designed for people who run fleets, not people who admire dashboards.</h2>
        </div>
        <div className="ops-board">
          <div className="ops-main">
            <div className="ops-row header"><span>fleet health</span><strong>live</strong></div>
            {[
              ["Pickup rate", "62%", "w-[62%]", "blue"],
              ["Average rating", "4.1 / 5", "w-[82%]", "green"],
              ["AC complaints", "34 reports", "w-[74%]", "red"],
              ["Late arrival", "27 reports", "w-[58%]", "amber"],
            ].map(([label, value, width, tone]) => (
              <div className="ops-row" key={label}>
                <span>{label}</span><strong>{value}</strong>
                <div className="ops-bar"><i className={`${width} ${tone}`} /></div>
              </div>
            ))}
          </div>
          <div className="ops-side">
            <span className="mono text-red">urgent</span>
            <h3>Rash driving detected</h3>
            <p>Passenger evidence, recording, driver, route and webhook status are attached to the escalation.</p>
            <div className="ops-chip-row"><span>call recording</span><span>transcript</span><span>driver</span></div>
          </div>
        </div>
      </section>

      <section id="pricing" className="landing-section pricing-section">
        <div className="section-heading">
          <div className="section-index"><span>05</span><i /> pricing <em>prepaid control</em></div>
          <h2>₹3.20 per connected minute. Nothing for unanswered calls.</h2>
          <p>Prepaid minute packs keep spend controlled before you scale. Billing uses a 30-second minimum per answered call. Credits never expire.</p>
        </div>
        <div className="pricing-grid">
          {packs.map((pack) => (
            <article key={pack.name} className="pricing-card">
              <span>{pack.name}</span>
              <strong>{pack.price}</strong>
              <em>{pack.minutes}</em>
              <p>{pack.caption}</p>
              <Link href="/login">{pack.name === "Trial" ? "start free" : "buy minutes"} →</Link>
            </article>
          ))}
        </div>
      </section>

      <section className="landing-section trust-section">
        <div className="section-heading compact">
          <div className="section-index"><span>06</span><i /> responsible outreach <em>service feedback only</em></div>
          <h2>Built for legitimate passenger feedback — not spam calling.</h2>
        </div>
        <div className="trust-grid">
          {trustItems.map((item) => <div key={item}><span>→</span>{item}</div>)}
        </div>
      </section>

      <section className="final-cta blueprint-grid">
        <div>
          <div className="section-index"><span>07</span><i /> pilot <em>start small</em></div>
          <h2>Run 20 passengers. Hear the difference. Then scale with evidence.</h2>
          <p>Create an operator account, upload a manifest and run a controlled pilot with real call recordings, extraction quality and escalation evidence.</p>
        </div>
        <div className="final-actions">
          <Link href="/login" className="primary-action">create free account →</Link>
          <Link href="/demo" className="secondary-action">try browser voice demo</Link>
        </div>
      </section>

      <footer className="landing-footer">
        <div className="brand-lockup"><span className="brand-mark"><i /></span><span><strong>FleetVoice</strong><small>voice operations ai</small></span></div>
        <p>Post-journey feedback infrastructure for Indian intercity fleets. Use only for legitimate service feedback with appropriate passenger consent.</p>
      </footer>
    </main>
  );
}
