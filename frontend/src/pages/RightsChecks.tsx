import { Fragment, useState, type FormEvent } from "react";
import { api, type Page } from "../api";
import { Alert, Badge, Field, PageHeader, Pager, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

type Check = {
  id: number; source_video_id: number; licence_id: number | null; content_id: number | null;
  publishing_job_id: number | null; context: string; platform: string | null; territory: string | null;
  status: string; results: Record<string, { passed: boolean; detail: string }>; reasons: string[];
  engine_version: string; checked_at: string;
};

export default function RightsChecks() {
  const [offset, setOffset] = useState(0);
  const [video, setVideo] = useState("");
  const list = useApi<Page<Check>>(`/rights/checks?limit=50&offset=${offset}${video ? `&source_video_id=${video}` : ""}`);
  const act = useAction();
  const [form, setForm] = useState({ source_video_id: "", platform: "", territory: "WORLDWIDE" });
  const [open, setOpen] = useState<number | null>(null);

  async function evaluate(e: FormEvent) {
    e.preventDefault();
    const body: Record<string, unknown> = { source_video_id: Number(form.source_video_id) };
    if (form.platform) body.platform = form.platform;
    if (form.territory) body.territory = form.territory;
    const out = await act.run(() => api<Check>("/rights/evaluate", "POST", body));
    if (out) { act.setMessage({ ok: out.status === "VERIFIED", text: `Result: ${out.status}${out.reasons.length ? " – " + out.reasons.join("; ") : ""}` }); list.reload(); }
  }

  return (
    <>
      <PageHeader title="Rights checks" subtitle="Immutable audit trail of every rights-engine decision: at discovery, before production, before rendering and before each upload." />
      <form onSubmit={evaluate} className="card mb-5 flex flex-wrap items-end gap-3">
        <Field label="Source video ID"><input className="input w-32" required value={form.source_video_id} onChange={(e) => setForm({ ...form, source_video_id: e.target.value })} /></Field>
        <Field label="Platform"><select className="input" value={form.platform} onChange={(e) => setForm({ ...form, platform: e.target.value })}>
          <option value="">any</option><option>youtube</option><option>facebook</option></select></Field>
        <Field label="Territory"><input className="input w-32" value={form.territory} onChange={(e) => setForm({ ...form, territory: e.target.value.toUpperCase() })} /></Field>
        <button className="btn" disabled={act.busy}>Evaluate now</button>
        <div className="ml-auto"><Field label="Filter by video"><input className="input w-32" value={video} onChange={(e) => { setVideo(e.target.value); setOffset(0); }} /></Field></div>
      </form>
      <Alert message={act.message} />
      <Alert message={list.error} />
      <Table head={["When", "Video", "Context", "Use", "Licence", "Result", "Reasons"]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((c) => (
          <Fragment key={c.id}>
            <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === c.id ? null : c.id)}>
              <td className="td text-xs">{fmtDate(c.checked_at)}</td>
              <td className="td">#{c.source_video_id}{c.content_id && <div className="text-xs text-slate-500">content #{c.content_id}</div>}</td>
              <td className="td">{c.context.replace("_", " ")}</td>
              <td className="td text-xs">{c.platform ?? "any platform"} · {c.territory ?? "any territory"}</td>
              <td className="td">{c.licence_id ? `#${c.licence_id}` : "–"}</td>
              <td className="td"><Badge value={c.status} /></td>
              <td className="td max-w-md text-xs text-red-700">{c.reasons.join("; ")}</td>
            </tr>
            {open === c.id && (
              <tr><td className="td bg-slate-50" colSpan={7}>
                <ul className="grid gap-1 text-xs md:grid-cols-2">
                  {Object.entries(c.results).map(([k, r]) => <li key={k}><span className={r.passed ? "text-emerald-700" : "text-red-700"}>{r.passed ? "✔" : "✘"} {k}</span> – {r.detail}</li>)}
                </ul>
                <div className="mt-1 text-xs text-slate-400">{c.engine_version}</div>
              </td></tr>
            )}
          </Fragment>
        ))}
      </Table>
      {list.data && <Pager total={list.data.total} limit={list.data.limit} offset={offset} onChange={setOffset} />}
    </>
  );
}
