import { Filters } from "./types";

export function FilterForm({
  filters,
  roles,
  change,
}: {
  filters: Filters;
  roles: string[];
  change: (f: Filters) => void;
}) {
  function set(key: keyof Filters, value: unknown) {
    const update = { ...filters };
    if (value === undefined || value === "") delete update[key];
    else Object.assign(update, { [key]: value });
    change(update);
  }
  function input(
    key: keyof Filters,
    label: string,
    type = "text",
    min = 0,
    max?: number,
  ) {
    return (
      <label key={key}>
        {label}
        <input
          type={type}
          min={type === "number" ? min : undefined}
          max={max}
          step={type === "number" ? "any" : undefined}
          value={String(filters[key] ?? "")}
          onChange={(e) =>
            set(
              key,
              type === "number" && e.target.value !== ""
                ? Number(e.target.value)
                : e.target.value,
            )
          }
        />
      </label>
    );
  }
  function list(
    key:
      | "skillsAll"
      | "skillsAny"
      | "skillsExclude"
      | "qualificationAny"
      | "qualificationExclude",
    label: string,
  ) {
    return (
      <label>
        {label}
        <input
          placeholder="Separate values with commas"
          value={(filters[key] || []).join(",")}
          onChange={(e) =>
            set(key, e.target.value ? e.target.value.split(",") : undefined)
          }
        />
      </label>
    );
  }
  return (
    <div className="filter-grid">
      <label>
        Designation
        <select
          value={filters.role || ""}
          onChange={(e) => set("role", e.target.value)}
        >
          <option value="">All roles</option>
          {Array.from(
            new Set([...roles, ...(filters.role ? [filters.role] : [])]),
          ).map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
      </label>
      {input("city", "Current city")}
      {input("experienceMin", "Experience from (years)", "number")}
      {input("experienceMax", "Experience to (years)", "number")}
      {list("skillsAll", "All of these skills")}
      {list("skillsAny", "Any of these skills")}
      {list("skillsExclude", "Exclude these skills")}
      {input("employer", "Current employer")}
      {input("lastEmployer", "Previous employer")}
      {list("qualificationAny", "Any of these qualifications")}
      {list("qualificationExclude", "Exclude qualifications")}
      {input("industry", "Industry (audited fields)")}
      {input("department", "Department (audited fields)")}
      {input("source", "Source")}
      <label>
        Salary basis
        <select
          value={filters.salaryBasis || "current"}
          onChange={(e) => set("salaryBasis", e.target.value)}
        >
          <option value="current">Current annual CTC</option>
          <option value="expected">Expected annual CTC</option>
        </select>
      </label>
      {input("ctcMin", "Minimum annual CTC (₹ lakh)", "number")}
      {input("ctcMax", "Maximum annual CTC (₹ lakh)", "number")}
      {input("noticeMin", "Notice from (days)", "number")}
      {input("noticeMax", "Notice to (days)", "number")}
      <label>
        Willing to relocate
        <select
          value={String(filters.relocation ?? "")}
          onChange={(e) =>
            set(
              "relocation",
              e.target.value === "" ? undefined : e.target.value === "true",
            )
          }
        >
          <option value="">Any response</option>
          <option value="true">Yes</option>
          <option value="false">No</option>
        </select>
      </label>
      {input("targetDate", "Target joining date", "date")}
      {input(
        "availabilityWindow",
        "Confirmation window (1–30 days)",
        "number",
        1,
        30,
      )}
      <label className="checkbox">
        <input
          type="checkbox"
          checked={!!filters.verifiedOnly}
          onChange={(e) => set("verifiedOnly", e.target.checked || undefined)}
        />
        Verified activity only
      </label>
    </div>
  );
}
