import { useState } from "react";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Pager, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

export type SourceVideo = {
  id: number; source_id: number; external_id: string; url: string; title_original: string;
  title_en: string | null; category: string | null; status: string; status_reason: string | null;
  educational_score: number | null; reliability_score: number | null; selection_score: number | null;
  discovered_at: string; published_at: string | null;
};

const STATUSES = ["", "discovered", "duplicate", "analysed", "rejected", "rights_blocked", "eligible", "selected", "in_production", "produced"];

export default function Discovery() {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const today = useApi<{ day: string; limit: number; selected: SourceVideo[] }>("/discovery/today");
  const list = useApi<Page<SourceVideo>>(`/source-videos?limit=50&offset=${offset}${status ? `&status=${status}` : ""}`);
  const act = useAction();
  const [mediaFor, setMediaFor] = useState<number | null>(null);

  async function runStage(stage: string) {
    const out = await act.run(() => api(`/discovery/run/${stage}`, "POST"));
    if (out) act.setMessage({ ok: true, text: `Stage "${stage}" finished: ${JSON.stringify(out)}` });
    today.reload();
    list.reload();
  }

  async function startProduction(id: number) {
    await act.run(() => api(`/source-videos/${id}/content`, "POST"), "Production started: see Content & review.");
    list.reload();
  }

  async function uploadMedia(id: number, file: File) {
    const fd = new FormData();
    fd.append("file", file);
    await act.run(() => api(`/source-videos/${id}/media`, "POST", fd), "Licensed source media uploaded.");
    setMediaFor(null);
  }

  return (
    <>
      <PageHeader
        title="Discovery"
        subtitle="Videos found in licensed feeds and manual registrations. Only videos with a verified licence become eligible; at most the daily limit are selected."
        actions={can() && (
          <>
            <button className="btn-secondary" disabled={act.busy} onClick={() => runStage("scan")}>Scan sources</button>
            <button className="btn-secondary" disabled={act.busy} onClick={() => runStage("analyse")}>Analyse</button>
            <button className="btn-secondary" disabled={act.busy} onClick={() => runStage("select")}>Rights + select</button>
            <button className="btn" disabled={act.busy} onClick={() => runStage("all")}>Run all</button>
          </>
        )}
      />
      <Alert message={act.message} />
      <div className="card mb-5">
        <div className="mb-2 font-semibold">Today's selection {today.data && `(${today.data.selected.length} / ${today.data.limit})`}</div>
        {today.data?.selected.length ? (
          <ul className="list-disc pl-5 text-sm">{today.data.selected.map((v) => <li key={v.id}>{v.title_en ?? v.title_original} <Badge value={v.status} /></li>)}</ul>
        ) : <div className="text-sm text-slate-500">Nothing selected yet today. Fewer than five eligible videos is fine: unlicensed material is never used to fill the quota.</div>}
      </div>
      <div className="mb-3 flex items-end gap-3">
        <Field label="Status">
          <select className="input" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
            {STATUSES.map((s) => <option key={s} value={s}>{s || "all"}</option>)}
          </select>
        </Field>
      </div>
      <Alert message={list.error} />
      <Table head={["ID", "Title", "Category", "Scores (edu / rel / sel)", "Status", "Discovered", ""]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((v) => (
          <tr key={v.id}>
            <td className="td">{v.id}</td>
            <td className="td">
              <div className="font-medium">{v.title_en ?? "(not translated yet)"}</div>
              <div className="text-xs text-slate-500">{v.title_original}</div>
              <a className="text-xs text-sky-700 hover:underline" href={v.url} target="_blank" rel="noreferrer noopener">original</a>
            </td>
            <td className="td">{v.category ?? "–"}</td>
            <td className="td">{[v.educational_score, v.reliability_score, v.selection_score].map((x) => (x == null ? "–" : x.toFixed(2))).join(" / ")}</td>
            <td className="td"><Badge value={v.status} />{v.status_reason && <div className="mt-1 max-w-xs text-xs text-slate-500">{v.status_reason}</div>}</td>
            <td className="td text-xs">{fmtDate(v.discovered_at)}</td>
            <td className="td whitespace-nowrap">
              {can("editor") && v.status === "selected" && <button className="btn-secondary mb-1" onClick={() => startProduction(v.id)}>Start production</button>}
              {can("editor") && ["selected", "in_production", "eligible"].includes(v.status) && (
                mediaFor === v.id ? (
                  <input type="file" accept="video/*,audio/*" className="text-xs" onChange={(e) => e.target.files?.[0] && uploadMedia(v.id, e.target.files[0])} />
                ) : <button className="btn-secondary" onClick={() => setMediaFor(v.id)}>Upload licensed media</button>
              )}
            </td>
          </tr>
        ))}
      </Table>
      {list.data && <Pager total={list.data.total} limit={list.data.limit} offset={offset} onChange={setOffset} />}
    </>
  );
}
