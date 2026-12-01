import { useState } from "react";
import { Report, Row, number, money, title } from "./types";

function DisplayTable({ rows }: { rows: Row[] }) {
  const columns = Array.from(
    new Set(rows.flatMap((r) => Object.keys(r))),
  ).filter(
    (key) =>
      !["currentSuppressed", "expectedSuppressed", "suppressed"].includes(key),
  );
  if (!rows.length)
    return <p className="hint">No observations in this section.</p>;
  return (
    <div className="overflow">
      <table>
        <thead>
          <tr>
            {columns.map((k) => (
              <th key={k}>{title(k)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {columns.map((k) => (
                <td key={k}>
                  {row[k] == null
                    ? /median|p\d+/i.test(k) || row.suppressed
                      ? "Insufficient sample"
                      : "—"
                    : typeof row[k] === "number"
                      ? number(row[k] as number)
                      : String(row[k])}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function CityMatrix({ rows }: { rows: Row[] }) {
  const bands = [...new Set(rows.map((row) => String(row.experience)))];
  const cities = [...new Set(rows.map((row) => String(row.city)))];
  if (!cities.length) return <p>No matching observations.</p>;
  const lookup = new Map(
    rows.map((row) => [JSON.stringify([row.city, row.experience]), row]),
  );
  const highest = rows.reduce(
    (m, row) => Math.max(m, Number(row.median) || 0),
    1,
  );
  return (
    <div className="overflow">
      <table>
        <caption>
          Median annual current CTC by city and experience, with valid salary
          counts.
        </caption>
        <thead>
          <tr>
            <th scope="col">City</th>
            {bands.map((b) => (
              <th scope="col" key={b}>
                {b}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {cities.map((c) => (
            <tr key={c}>
              <th scope="row">{c}</th>
              {bands.map((b) => {
                const cell = lookup.get(JSON.stringify([c, b]));
                if (!cell) return <td key={b}>—</td>;
                const salary =
                  typeof cell.median === "number" ? cell.median : null;
                return (
                  <td
                    key={b}
                    style={
                      salary == null
                        ? undefined
                        : {
                            backgroundColor:
                              "hsl(155 30% " +
                              (97 - (30 * salary) / highest) +
                              "%)",
                          }
                    }
                  >
                    {money(salary)}
                    <br />
                    <small>n = {cell.currentN}</small>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function ReportView({ report }: { report: Report }) {
  const [section, setSection] = useState("city");
  const m = report.metrics;
  const highest = Math.max(1, ...report.roles.map((r) => r.count));
  const entries = Object.entries(report.sections);
  const shown = report.sections[section] || entries[0]?.[1];
  const percentiles = ["p10", "p25", "p50", "p75", "p90"] as const;
  const salaries = percentiles.map((p) => m.current?.[p]);
  const peak = Math.max(...salaries.map((x) => x || 0), 1);
  return (
    <>
      <section className="kpis" aria-label="Pool metrics">
        {[
          [
            report.countLabel || "Talent pool",
            number(report.count),
            "In selected cohort",
          ],
          [
            "Median current CTC",
            money(m.current?.p50),
            m.currentN + " valid salaries",
          ],
          [
            "Median expected CTC",
            money(m.expected?.p50),
            m.expectedN + " valid salaries",
          ],
          [
            "Median expected hike",
            m.hike == null ? "Insufficient sample" : number(m.hike) + "%",
            m.pairedN + " comparable pairs",
          ],
        ].map(([label, value, detail]) => (
          <article key={label}>
            <span>{label}</span>
            <strong
              className={value === "Insufficient sample" ? "small-value" : ""}
            >
              {value}
            </strong>
            <small>{detail}</small>
          </article>
        ))}
      </section>
      <div className="charts">
        <article className="panel">
          <h2>Talent by designation</h2>
          <p className="hint">
            Largest roles by {report.countLabel?.toLowerCase() || "count"}
          </p>
          <div className="rank-list">
            {report.roles.slice(0, 6).map((role) => (
              <div className="rank" key={role.name}>
                <span>{role.name}</span>
                <b>{number(role.count)}</b>
                <div>
                  <i style={{ width: (100 * role.count) / highest + "%" }} />
                </div>
              </div>
            ))}
            {!report.roles.length && <p>No matching roles.</p>}
          </div>
        </article>
        <article className="panel">
          <h2>Current compensation</h2>
          <p className="hint">Annual CTC by percentile · ₹ lakh</p>
          {salaries.some((x) => x != null) ? (
            <div className="columns">
              {percentiles.map((p, i) => (
                <div key={p}>
                  <strong>
                    {salaries[i] == null ? "—" : number(salaries[i]!)}
                  </strong>
                  <i
                    style={{ height: (100 * (salaries[i] || 0)) / peak + "px" }}
                  />
                  <span>{p.toUpperCase()}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="muted-box">
              Insufficient sample for salary percentiles.
            </p>
          )}
          <p className="foot">
            Available by target date{" "}
            <b>
              {m.available == null
                ? "Unverified or no target date"
                : number(m.available)}
            </b>
          </p>
        </article>
      </div>
      <div className="chips" aria-label="Eligibility">
        <span>Confirmed · {report.eligibility.confirmed}</span>
        <span>Needs verification · {report.eligibility.needsVerification}</span>
        <span>Related · {report.eligibility.related}</span>
        <span>Ineligible · {report.eligibility.ineligible}</span>
      </div>
      <section className="panel" id="designation">
        <h2>Designation breakdown</h2>
        <div className="overflow">
          <table>
            <thead>
              <tr>
                <th>Designation</th>
                <th>Count</th>
                <th>Median current CTC</th>
                <th>Median expected CTC</th>
              </tr>
            </thead>
            <tbody>
              {report.roles.map((r) => (
                <tr key={r.name}>
                  <td>{r.name}</td>
                  <td>{number(r.count)}</td>
                  <td>{money(r.median)}</td>
                  <td>{money(r.expectedMedian)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!report.roles.length && (
          <p className="hint">No matching roles for these filters.</p>
        )}
      </section>
      <section className="panel" id="distributions">
        <div className="section-head">
          <h2>Distributions</h2>
          {entries.length > 0 && (
            <select
              aria-label="Distribution"
              value={report.sections[section] ? section : entries[0][0]}
              onChange={(e) => setSection(e.target.value)}
            >
              {entries.map(([k, v]) => (
                <option key={k} value={k}>
                  {v.title || title(k)}
                </option>
              ))}
            </select>
          )}
        </div>
        {shown && (
          <>
            <p className="hint">
              {shown.title} · {shown.status}
            </p>
            {section === "cityExperience" ? (
              <CityMatrix rows={shown.rows} />
            ) : (
              <DisplayTable rows={shown.rows || []} />
            )}
          </>
        )}
      </section>
      <details className="panel">
        <summary>Coverage and methodology</summary>
        <p>
          Annual CTC is shown in INR lakh. Each salary measure requires 10 valid
          observations. Hike is the median across comparable current and
          expected salary pairs.
        </p>
        <dl>
          {Object.entries(report.coverage || {}).map(([k, v]) => (
            <div key={k}>
              <dt>{title(k)}</dt>
              <dd>
                {v && typeof v === "object"
                  ? Object.entries(v)
                      .map(([name, val]) => title(name) + " · " + val)
                      .join(" / ")
                  : String(v ?? "Unknown")}
              </dd>
            </div>
          ))}
        </dl>
      </details>
    </>
  );
}
