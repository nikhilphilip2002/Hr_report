export type Filters = {
  role?: string;
  city?: string;
  employer?: string;
  lastEmployer?: string;
  source?: string;
  qualification?: string;
  qualificationAny?: string[];
  qualificationExclude?: string[];
  industry?: string;
  department?: string;
  relocation?: boolean;
  skillsAll?: string[];
  skillsAny?: string[];
  skillsExclude?: string[];
  experienceMin?: number;
  experienceMax?: number;
  ctcMin?: number;
  ctcMax?: number;
  noticeMin?: number;
  noticeMax?: number;
  salaryBasis?: string;
  targetDate?: string;
  availabilityWindow?: number;
  verifiedOnly?: boolean;
  skillCombinations?: string[][];
};
export type Snapshot = {
  id: string;
  source: string;
  refreshedAt: string;
  records: number;
  scope?: string;
};
export type Status = {
  snapshot: Snapshot | null;
  roles: string[];
  reports: { id: string; createdAt: string; role?: string; source?: string }[];
};
type Quartiles = {
  p10: number | null;
  p25: number | null;
  p50: number | null;
  p75: number | null;
  p90: number | null;
};
export type Row = Record<string, string | number | boolean | null>;
export type Section = { title: string; status: string; rows: Row[] };
export type Report = {
  id: string;
  filters: Filters;
  createdAt: string;
  snapshot: Snapshot;
  count: number;
  countLabel: string;
  unit: string;
  roles: {
    name: string;
    count: number;
    median: number | null;
    currentN: number;
    expectedN: number;
    expectedMedian: number | null;
  }[];
  metrics: {
    current: Quartiles;
    expected: Quartiles;
    hike: number | null;
    currentN: number;
    expectedN: number;
    pairedN: number;
    available: number | null;
  };
  eligibility: Record<string, number>;
  sections: Record<string, Section>;
  coverage: Record<string, unknown>;
  summary: string;
};
export const number = (x: number) =>
  x.toLocaleString("en-IN", { maximumFractionDigits: 2 });
export const money = (x?: number | null) =>
  x == null ? "Insufficient sample" : "₹" + number(x) + " L";
export const when = (value: string) =>
  new Date(value).toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
export function title(key: string) {
  const names: Record<string, string> = {
    currentN: "Valid current",
    expectedN: "Valid expected",
    median: "Median CTC (₹ lakh)",
    expectedMedian: "Expected median (₹ lakh)",
    share: "Share",
    count: "Count",
  };
  return (
    names[key] ||
    key
      .replace(/([a-z])([A-Z])/g, "$1 $2")
      .replace(/^./, (x) => x.toUpperCase())
  );
}
