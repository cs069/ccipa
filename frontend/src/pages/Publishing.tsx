import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Pager, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

type Job = {
  id: number; content_id: number; target: string; title: string; privacy_status: string;
  scheduled_at: string | null; status: string; attempts: number; max_attempts: number;
  next_attempt_at: string | null; external_video_id: string | null; publication_url: string | null;
  last_error_code: string | null; last_error: string | null; published_at: string | null;
};
type Detail = Job & { results: { attempt_number: number; outcome: string; http_status: number | null; error_message: string | null; started_at: string }[]; description: string };

const STATUSES = ["", "scheduled", "retry_wait", "uploading", "processing", "published", "failed", "blocked", "cancelled", "taken_down"];

export default function Publishing() {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const list = useApi<Page<Job>>(`/publishing-jobs?limit=50&offset=${offset}${status ? `&status=${status}` : ""}`);
  const act = useAction();
  const [open, setOpen] = useState<Detail | null>(null);

  async function run(includeFuture: boolean) {
    const out = await act.run(() => api(`/publishing/run${includeFuture ? "?include_future=true" : ""}`, "POST"));
    if (out) act.setMessage({ ok: true, text: JSON.stringify(out) });
    list.reload();
  }
  async function jobAction(j: Job, verb: "cancel" | "retry") {
    await act.run(() => api(`/publishing-jobs/${j.id}/${verb}`, "POST"), `Job ${verb} done.`);
    list.reload();
  }
  async function show(j: Job) {
    if (open?.id === j.id) { setOpen(null); return; }
    setOpen(await api<Detail>(`/publishing-jobs/${j.id}`));
  }

  return (
    <>
      <PageHeader title="Publishing queue" subtitle="Each upload is re-checked by the rights engine first. Uploads are private unless public publishing is switched on globally and for the account."
        actions={can() && (<>
          <button className="btn-secondary" disabled={act.busy} onClick={() => run(false)}>Run due jobs</button>
          <button className="btn-secondary" disabled={act.busy} onClick={() => run(true)} title="Testing: also runs jobs scheduled for later slots">Run all now (testing)</button>
        </>)} />
      <Alert message={act.message} />
      <div className="mb-3"><Field label="Status"><select className="input w-48" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
        {STATUSES.map((s) => <option key={s} value={s}>{s || "all"}</option>)}</select></Field></div>
      <Alert message={list.error} />
      <Table head={["ID", "Slot", "Target", "Title", "Privacy", "Status", "Attempts", "Result", ""]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((j) => (
          <Fragment key={j.id}>
            <tr className="cursor-pointer hover:bg-slate-50" onClick={() => show(j)}>
              <td className="td">{j.id}</td>
              <td className="td text-xs">{fmtDate(j.scheduled_at)}</td>
              <td className="td text-xs">{j.target.replace("_", " ")}</td>
              <td className="td"><Link className="text-sky-700 hover:underline" to={`/content/${j.content_id}`} onClick={(e) => e.stopPropagation()}>{j.title}</Link></td>
              <td className="td"><Badge value={j.privacy_status} /></td>
              <td className="td"><Badge value={j.status} /></td>
              <td className="td text-xs">{j.attempts}/{j.max_attempts}{j.next_attempt_at && j.status === "retry_wait" && <div>next {fmtDate(j.next_attempt_at)}</div>}</td>
              <td className="td max-w-xs text-xs">
                {j.publication_url && (j.publication_url.startsWith("http") ? <a className="text-sky-700 hover:underline" href={j.publication_url} target="_blank" rel="noreferrer noopener" onClick={(e) => e.stopPropagation()}>{j.publication_url}</a> : <span>{j.publication_url}</span>)}
                {j.last_error && <div className={j.status === "published" ? "text-amber-700" : "text-red-700"}>{j.last_error_code ? `[${j.last_error_code}] ` : ""}{j.last_error}</div>}
              </td>
              <td className="td whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                {can("editor") && ["scheduled", "retry_wait", "blocked", "failed"].includes(j.status) && <button className="btn-secondary mr-1" onClick={() => jobAction(j, "cancel")}>Cancel</button>}
                {can() && ["failed", "blocked", "cancelled"].includes(j.status) && <button className="btn-secondary" onClick={() => jobAction(j, "retry")}>Retry</button>}
              </td>
            </tr>
            {open?.id === j.id && (
              <tr><td className="td bg-slate-50" colSpan={9}>
                <div className="mb-2 whitespace-pre-wrap text-xs text-slate-600">{open.description}</div>
                <ul className="text-xs">{open.results.map((r) => <li key={r.attempt_number}>#{r.attempt_number} {fmtDate(r.started_at)} <Badge value={r.outcome} /> {r.http_status ?? ""} {r.error_message}</li>)}</ul>
                {open.results.length === 0 && <div className="text-xs text-slate-400">No attempts yet.</div>}
              </td></tr>
            )}
          </Fragment>
        ))}
      </Table>
      {list.data && <Pager total={list.data.total} limit={list.data.limit} offset={offset} onChange={setOffset} />}
    </>
  );
}
