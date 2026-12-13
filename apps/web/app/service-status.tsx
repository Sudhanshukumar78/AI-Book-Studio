"use client";

import { useCallback, useEffect, useState } from "react";

type ServiceState = "checking" | "online" | "offline";
const API_BASE = process.env.NEXT_PUBLIC_STUDIO_API_URL ?? "http://localhost:8000";

export default function ServiceStatus() {
  const [state, setState] = useState<ServiceState>("checking");
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);

  const checkConnection = useCallback(async () => {
    setState("checking");
    try {
      const response = await fetch(API_BASE + "/health/live", {
        cache: "no-store",
        signal: AbortSignal.timeout(5000),
      });
      const result: unknown = await response.json();
      if (!response.ok || typeof result !== "object" || result === null || !("status" in result) || result.status !== "ok") {
        throw new Error("The API returned an unhealthy response.");
      }
      setState("online");
    } catch {
      setState("offline");
    } finally {
      setCheckedAt(new Date());
    }
  }, []);

  useEffect(() => {
    void checkConnection();
  }, [checkConnection]);

  const statusText = state === "checking" ? "Checking" : state === "online" ? "Connected" : "Unavailable";

  return (
    <section className="status-card" aria-labelledby="api-heading">
      <div className="status-top">
        <div>
          <p className="eyebrow">LIVE SERVICE CHECK</p>
          <h2 id="api-heading">Studio API</h2>
        </div>
        <span className={"status-badge " + state} role="status" aria-live="polite">
          <span className="status-light" aria-hidden="true" />
          {statusText}
        </span>
      </div>
      <p className="status-copy">
        {state === "online"
          ? "The API is responding and ready for the next approved phase."
          : state === "checking"
            ? "Checking the API health endpoint…"
            : "The API did not respond. Start the local API service, then check again."}
      </p>
      <div className="status-footer">
        <code>{API_BASE}/health/live</code>
        <div className="status-actions">
          {checkedAt && <span className="checked-at">Checked {checkedAt.toLocaleTimeString()}</span>}
          <button type="button" onClick={() => void checkConnection()} disabled={state === "checking"}>
            {state === "checking" ? "Checking…" : "Check again"}
          </button>
        </div>
      </div>
    </section>
  );
}
