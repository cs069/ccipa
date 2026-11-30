import type { ReactNode } from "react";

export function fmtDate(v?: string | null): string {
  if (!v) return "–";
  return new Date(v).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

const TONES: Record<string, string> = {
  green: "bg-emerald-100 text-emerald-800",
  red: "bg-red-100 text-red-800",
  amber: "bg-amber-100 text-amber-800",
  blue: "bg-sky-100 text-sky-800",
  slate: "bg-slate-100 text-slate-700",
};

const STATUS_TONE: Record<string, string> = {
  VERIFIED: "green", PENDING: "amber", BLOCKED: "red", EXPIRED: "red", REVOKED: "red",
  published: "green", ready: "green", approved: "green", supported: "green", eligible: "green",
  selected: "blue", in_production: "blue", produced: "green", narration: "blue",
  rendering: "blue", scripting: "blue", transcribing: "blue", fact_checking: "blue",
  awaiting_review: "amber", scheduled: "blue", retry_wait: "amber", uploading: "blue",
  processing: "blue", partially_supported: "amber", uncertain: "amber", draft: "slate",
  failed: "red", fact_check_failed: "red", rights_blocked: "red", blocked: "red",
  rejected: "red", unsupported: "red", misleading: "red", taken_down: "red",
  cancelled: "slate", superseded: "slate", duplicate: "slate", discovered: "slate",
  analysed: "slate", open: "amber", under_review: "amber", upheld: "red", withdrawn: "slate",
  private: "slate", unlisted: "amber", public: "green", success: "green",
  transient_error: "amber", permanent_error: "red", done: "green", not_configured: "red",
};

export function Badge({ value, tone }: { value: string | null | undefined; tone?: string }) {
  const v = value ?? "–";
  const cls = TONES[tone ?? STATUS_TONE[v] ?? "slate"];
  return <span className={`inline-block rounded px-1.5 py-0.5 text-xs font-medium ${cls}`}>{v.replaceAll("_", " ")}</span>;
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div>
        <h1 className="text-xl font-semibold">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-sm text-slate-500">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

export function Alert({ message }: { message: { ok: boolean; text: string } | null | string }) {
  if (!message) return null;
  const m = typeof message === "string" ? { ok: false, text: message } : message;
  return (
    <div className={`mb-4 rounded-md border px-3 py-2 text-sm ${m.ok ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-red-200 bg-red-50 text-red-800"}`}>
      {m.text}
    </div>
  );
}

export function Table({ head, children, empty }: { head: string[]; children: ReactNode; empty?: boolean }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="min-w-full">
        <thead className="bg-slate-50">
          <tr>{head.map((h) => <th key={h} className="th">{h}</th>)}</tr>
        </thead>
        <tbody>
          {children}
          {empty && (
            <tr><td className="td text-center text-slate-400" colSpan={head.length}>Nothing here yet.</td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block">
      <span className="label">{label}</span>
      {children}
    </label>
  );
}

export function Stat({ label, value, tone }: { label: string; value: ReactNode; tone?: "red" | "amber" | "green" }) {
  const color = tone === "red" ? "text-red-600" : tone === "amber" ? "text-amber-600" : tone === "green" ? "text-emerald-600" : "text-slate-900";
  return (
    <div className="card">
      <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold ${color}`}>{value}</div>
    </div>
  );
}

export function Pager({ total, limit, offset, onChange }: { total: number; limit: number; offset: number; onChange: (o: number) => void }) {
  if (total <= limit) return null;
  return (
    <div className="mt-3 flex items-center gap-2 text-sm text-slate-600">
      <button className="btn-secondary" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>Previous</button>
      <span>{offset + 1}–{Math.min(total, offset + limit)} of {total}</span>
      <button className="btn-secondary" disabled={offset + limit >= total} onClick={() => onChange(offset + limit)}>Next</button>
    </div>
  );
}

export function JsonBlock({ value }: { value: unknown }) {
  return <pre className="max-h-80 overflow-auto rounded bg-slate-900 p-3 text-xs text-slate-100">{JSON.stringify(value, null, 2)}</pre>;
}
