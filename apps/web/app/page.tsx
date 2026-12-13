import ServiceStatus from "./service-status";

export default function Home() {
  return (
    <main className="shell">
      <aside className="rail" aria-label="Studio navigation">
        <a className="brand" href="#home" aria-label="Studio home">
          <span className="brand-mark">S</span>
          <span>STUDIO</span>
        </a>
        <div className="rail-label">WORKSPACE</div>
        <div className="nav-item active"><span className="nav-dot" />Foundation</div>
        <div className="rail-note">Book projects and production tools will arrive in their approved phases.</div>
        <div className="rail-bottom"><span className="avatar">P0</span><span>Project foundation</span></div>
      </aside>
      <section className="main-panel" id="home">
        <header className="topbar">
          <span>UNIVERSAL AI WRITING & PUBLISHING STUDIO</span>
          <span className="phase-pill">PHASE P0</span>
        </header>
        <div className="content">
          <div className="welcome">
            <p className="eyebrow">YOUR BOOK PRODUCTION WORKSPACE</p>
            <h1>A thoughtful foundation<br />for your next book.</h1>
            <p className="lead">The workspace is being built one approved phase at a time. Check the API connection below while the manuscript foundation takes shape.</p>
          </div>
          <ServiceStatus />
          <section className="foundation" aria-labelledby="foundation-heading">
            <div className="section-heading">
              <div><p className="eyebrow">READY IN THIS FOUNDATION</p><h2 id="foundation-heading">The groundwork</h2></div>
            </div>
            <div className="foundation-list">
              <div className="foundation-item"><span className="check" aria-hidden="true">✓</span><div><h3>API service</h3><p>FastAPI health endpoint and route checks.</p></div><span className="item-state">READY</span></div>
              <div className="foundation-item"><span className="check" aria-hidden="true">✓</span><div><h3>Local data services</h3><p>PostgreSQL and Redis Compose configuration.</p></div><span className="item-state">READY</span></div>
              <div className="foundation-item"><span className="check" aria-hidden="true">✓</span><div><h3>Web workspace</h3><p>Responsive Next.js shell and continuous integration.</p></div><span className="item-state">READY</span></div>
            </div>
          </section>
          <section className="next-step" aria-labelledby="next-step-heading">
            <span className="next-step-number">NEXT</span>
            <div><p className="eyebrow">AWAITING P0 ACCEPTANCE</p><h2 id="next-step-heading">P1 · Canonical manuscript model</h2><p>The next phase will define the versioned book structure shared by web, Android, iOS, and every publishing format.</p></div>
          </section>
          <footer>Every manuscript component will remain editable, versioned, and under your control.</footer>
        </div>
      </section>
    </main>
  );
}
