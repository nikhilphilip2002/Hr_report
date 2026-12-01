"use client";
import { useEffect, useRef, useState } from "react";
import { FilterForm } from "./Filters";
import { ReportView } from "./ReportView";
import { Filters, Report, Status, when, title } from "./types";

async function api<T>(
  path: string,
  method = "GET",
  data?: unknown,
): Promise<T> {
  const res = await fetch("/api/" + path, {
    method,
    cache: "no-store",
    headers: method === "GET" ? {} : { "Content-Type": "application/json" },
    body: method === "GET" ? undefined : JSON.stringify(data ?? {}),
  });
  if (!res.ok) {
    const problem = await res.json().catch(() => ({}));
    const detail = problem.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail
              .map((x: { loc?: string[]; msg?: string }) =>
                [x.loc?.slice(-1)[0], x.msg].filter(Boolean).join(" · "),
              )
              .join(". ")
          : "The request could not be completed.";
    throw new Error(message);
  }
  return res.json();
}
const initial: Status = { snapshot: null, roles: [], reports: [] };
const labelSource = (source?: string) =>
  source === "demo"
    ? "Synthetic demo"
    : source === "live"
      ? "Live API"
      : source || "No snapshot";
export default function Workspace() {
  const [status, setStatus] = useState<Status>(initial);
  const [report, setReport] = useState<Report | null>(null);
  const [filters, setFilters] = useState<Filters>({});
  const [query, setQuery] = useState("");
  const [summary, setSummary] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("Connecting");
  const [editing, setEditing] = useState(false);
  const [view, setView] = useState<"overview" | "saved">("overview");
  const working = useRef(false);
  function display(r: Report) {
    setReport(r);
    setFilters(r.filters || {});
    setSummary(r.summary);
    setView("overview");
  }
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const s = await api<Status>("status");
        if (!active) return;
        setStatus(s);
        if (s.reports.length) {
          const r = await api<Report>("reports/" + s.reports[0].id);
          if (active) display(r);
        }
      } catch (e) {
        if (active) setError((e as Error).message);
      } finally {
        if (active) setBusy("");
      }
    })();
    return () => {
      active = false;
    };
  }, []);
  async function run(label: string, fn: () => Promise<void>) {
    if (working.current) return;
    working.current = true;
    setBusy(label);
    setError("");
    setNotice("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      working.current = false;
      setBusy("");
    }
  }
  async function generate(criteria: Filters) {
    const cleaned = { ...criteria };
    for (const key of [
      "skillsAll",
      "skillsAny",
      "skillsExclude",
      "qualificationAny",
      "qualificationExclude",
    ] as const)
      if (cleaned[key])
        cleaned[key] = cleaned[key]?.map((s) => s.trim()).filter(Boolean);
    const r = await api<Report>("reports", "POST", { filters: cleaned });
    display(r);
    setEditing(false);
    setStatus(await api<Status>("status"));
  }
  async function downloadReport(id: string, format: "pdf" | "xlsx") {
    const response = await fetch(
      "/api/reports/" + id + "/export?format=" + format,
    );
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.detail || "Could not export this report.");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "aroha-talent-" + id.slice(0, 8) + "." + format;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function refresh(demo = false) {
    void run(
      demo ? "Loading synthetic demo" : "Refreshing live data",
      async () => {
        if (demo) {
          await api("demo", "POST");
        } else {
          type RefreshJob = {
            id: string;
            state: "running" | "completed" | "failed";
            detail?: string;
          };
          let job = await api<RefreshJob>("refresh/jobs", "POST");
          while (job.state === "running") {
            await new Promise((resolve) => setTimeout(resolve, 2000));
            job = await api<RefreshJob>("refresh/jobs/" + job.id);
          }
          if (job.state !== "completed")
            throw new Error(job.detail || "The refresh failed.");
        }
        setStatus(await api<Status>("status"));
        await generate({});
        setNotice(
          demo ? "Synthetic dataset loaded." : "Live refresh complete.",
        );
      },
    );
  }
  const blocked = Boolean(busy);
  const unsaved = report && summary !== report.summary;
  const snapshot = report?.snapshot || status.snapshot;
  return (
    <div className="shell">
      <aside className="rail">
        <div className="brand">
          <span aria-hidden="true">a</span>aroha
        </div>
        <nav aria-label="Workspace">
          <button
            aria-current={view === "overview" ? "page" : undefined}
            onClick={() => setView("overview")}
          >
            Talent overview
          </button>
          <button
            aria-current={view === "saved" ? "page" : undefined}
            onClick={() => setView("saved")}
          >
            Saved reports <small>{status.reports.length}</small>
          </button>
        </nav>
        <div className="rail-footer">
          <i /> Local analyst workspace
        </div>
      </aside>
      <main>
        <header>
          <div className="breadcrumb">
            Talent Intelligence <span>/</span>{" "}
            {view === "overview" ? "Overview" : "Saved reports"}
          </div>
          <div className="headline">
            <div>
              <h1>
                {view === "overview" ? "Talent overview" : "Saved reports"}
              </h1>
              <p>
                {view === "overview"
                  ? "Availability and compensation across Aroha’s internal talent pool."
                  : "Reopen reports from the stored snapshot."}
              </p>
            </div>
            <button
              className="primary"
              disabled={blocked}
              onClick={() => refresh()}
            >
              ↻ &nbsp; Refresh live data
            </button>
          </div>
        </header>
        <div aria-live="polite">
          {busy && <p className="message">{busy}…</p>}
          {notice && <p className="message">{notice}</p>}
        </div>
        {error && (
          <p className="alert" role="alert">
            {error}
          </p>
        )}
        {view === "saved" ? (
          <section className="panel">
            <h2>Report history</h2>
            {!status.reports.length ? (
              <p>No saved reports yet.</p>
            ) : (
              <ul className="history">
                {status.reports.map((r) => (
                  <li key={r.id}>
                    <span>
                      <b>{r.role || "All roles"}</b>
                      <small>
                        {when(r.createdAt)}
                        {r.source ? " · " + labelSource(r.source) : ""}
                      </small>
                    </span>
                    <button
                      disabled={blocked}
                      onClick={() =>
                        void run("Opening report", async () =>
                          display(await api<Report>("reports/" + r.id)),
                        )
                      }
                    >
                      Open report
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </section>
        ) : (
          <>
            <section className="source">
              <div>
                <span className="source-dot"></span>
                <b>{labelSource(snapshot?.source)}</b>
              </div>
              <span>
                {snapshot
                  ? "Refreshed " + when(snapshot.refreshedAt)
                  : "Awaiting first refresh"}
              </span>
              {snapshot && (
                <span>
                  {snapshot.records.toLocaleString("en-IN")} source records
                </span>
              )}
              {snapshot?.source === "live" && <span>{snapshot.scope}</span>}
            </section>
            {!snapshot ? (
              <section className="empty panel">
                <h2>Your talent pool starts here</h2>
                <p>
                  Refresh the candidate API to create your first report. You can
                  also explore the report layout with a labeled synthetic
                  dataset.
                </p>
                <button disabled={blocked} onClick={() => refresh(true)}>
                  Explore synthetic demo
                </button>
              </section>
            ) : (
              <>
                <div className="toolbar">
                  <div>
                    <span className="muted">Cohort</span>{" "}
                    <strong>{report?.filters.role || "All roles"}</strong>
                  </div>
                  <button
                    disabled={blocked}
                    aria-expanded={editing}
                    onClick={() => setEditing(!editing)}
                  >
                    {editing ? "Close filters" : "Edit filters"}
                  </button>
                  {!report && (
                    <button
                      disabled={blocked}
                      onClick={() =>
                        void run("Generating report", () => generate({}))
                      }
                    >
                      Generate report
                    </button>
                  )}
                </div>
                {editing && (
                  <section className="panel">
                    <h2>Report filters</h2>
                    <p className="hint">
                      Apply criteria to the latest completed snapshot. Saved
                      reports keep their original figures.
                    </p>
                    <label>
                      Describe the cohort
                      <div className="query">
                        <input
                          value={query}
                          onChange={(e) => setQuery(e.target.value)}
                          placeholder="Accountants in Bengaluru with 5–8 years of experience"
                        />
                        <button
                          disabled={blocked || !query.trim()}
                          onClick={() =>
                            void run("Drafting filters", async () => {
                              const result = await api<{
                                available: boolean;
                                filters: Filters;
                              }>("parse", "POST", { query });
                              if (result.available) {
                                setFilters(result.filters);
                                setNotice(
                                  "Draft ready. Review the criteria before applying.",
                                );
                              } else
                                setNotice(
                                  "Filter assistant unavailable. Enter criteria below.",
                                );
                            })
                          }
                        >
                          Draft filters
                        </button>
                      </div>
                    </label>
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        void run("Generating report", () => generate(filters));
                      }}
                    >
                      <FilterForm
                        filters={filters}
                        roles={status.roles}
                        change={setFilters}
                      />
                      <div className="actions">
                        <button
                          type="submit"
                          className="primary"
                          disabled={blocked}
                        >
                          Apply and save report
                        </button>
                        <button
                          type="button"
                          disabled={blocked}
                          onClick={() => setFilters({})}
                        >
                          Reset criteria
                        </button>
                      </div>
                    </form>
                  </section>
                )}
                {report && (
                  <>
                    {Object.entries(report.filters).filter(
                      ([k, v]) =>
                        v != null &&
                        !(Array.isArray(v) && !v.length) &&
                        v !== false &&
                        !(k === "salaryBasis" && v === "current"),
                    ).length > 0 && (
                      <div className="chips">
                        {Object.entries(report.filters)
                          .filter(
                            ([k, v]) =>
                              v != null &&
                              !(Array.isArray(v) && !v.length) &&
                              v !== false &&
                              !(k === "salaryBasis" && v === "current"),
                          )
                          .map(([k, v]) => (
                            <span key={k}>
                              {title(k)} · {String(v)}
                            </span>
                          ))}
                      </div>
                    )}
                    <ReportView report={report} />
                    <section className="panel">
                      <h2>Executive summary</h2>
                      <label htmlFor="summary" className="hint">
                        Review the wording before exporting.
                      </label>
                      <textarea
                        id="summary"
                        rows={4}
                        value={summary}
                        onChange={(e) => setSummary(e.target.value)}
                        maxLength={8000}
                      />
                      <div className="actions">
                        <button
                          disabled={blocked || !unsaved || !summary.trim()}
                          onClick={() =>
                            void run("Saving summary", async () => {
                              const r = await api<Report>(
                                "reports/" + report.id,
                                "PATCH",
                                { summary },
                              );
                              display(r);
                              setNotice("Summary saved.");
                            })
                          }
                        >
                          Save wording
                        </button>
                        {unsaved && (
                          <button onClick={() => setSummary(report.summary)}>
                            Discard edits
                          </button>
                        )}
                      </div>
                    </section>
                    <section className="export">
                      <div>
                        <h2>Export report</h2>
                        <p>
                          {unsaved
                            ? "Save or discard your summary edits to export."
                            : "Download this saved snapshot, including filters and coverage."}
                        </p>
                      </div>
                      <div className="actions">
                        {(["pdf", "xlsx"] as const).map((fmt) =>
                          unsaved ? (
                            <button disabled key={fmt}>
                              {fmt.toUpperCase()}
                            </button>
                          ) : (
                            <button
                              className={fmt === "pdf" ? "primary" : ""}
                              key={fmt}
                              disabled={blocked}
                              onClick={() =>
                                void run("Preparing download", () =>
                                  downloadReport(report.id, fmt),
                                )
                              }
                            >
                              {"Download " + (fmt === "pdf" ? "PDF" : "Excel")}
                            </button>
                          ),
                        )}
                      </div>
                    </section>
                  </>
                )}
              </>
            )}
          </>
        )}
      </main>
    </div>
  );
}
