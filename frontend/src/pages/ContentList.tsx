import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Pager, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

export type Content = {
  id: number; source_video_id: number; licence_id: number | null; title: string; topic: string | null;
  category: string; status: string; status_reason: string | null; attribution_text: string | null;
  is_demo: boolean; ai_provider: string | null; narration_voice: string | null; narration_style: string | null;
  narration_speed: number; created_at: string; updated_at: string;
};

const STATUSES = ["", "draft", "transcribing", "scripting", "fact_checking", "fact_check_failed", "awaiting_review", "narration", "rendering", "ready", "publishing", "published", "failed", "blocked", "taken_down"];

export default function ContentList() {
  const { can } = useAuth();
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const list = useApi<Page<Content>>(`/content?limit=50&offset=${offset}${status ? `&status=${status}` : ""}`);
  const act = useAction();

  async function run(stage: string) {
    const out = await act.run(() => api(`/production/run/${stage}`, "POST"));
    if (out) act.setMessage({ ok: true, text: `${stage}: ${JSON.stringify(out)}` });
    list.reload();
  }

  return (
    <>
      <PageHeader title="Content & review" subtitle="Original English adaptations. Pipeline: prepare (09:00) → fact-check (10:00) → human review → render (from 11:00) → publish."
        actions={can() && (<>
          <button className="btn-secondary" disabled={act.busy} onClick={() => run("prepare")}>Run prepare</button>
          <button className="btn-secondary" disabled={act.busy} onClick={() => run("fact_check")}>Run fact-check</button>
          <button className="btn-secondary" disabled={act.busy} onClick={() => run("render")}>Run render</button>
        </>)} />
      <Alert message={act.message} />
      <div className="mb-3"><Field label="Status">
        <select className="input w-56" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
          {STATUSES.map((s) => <option key={s} value={s}>{s || "all"}</option>)}
        </select></Field></div>
      <Alert message={list.error} />
      <Table head={["ID", "Title", "Category", "Status", "AI", "Updated"]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((c) => (
          <tr key={c.id} className="hover:bg-slate-50">
            <td className="td">{c.id}</td>
            <td className="td"><Link className="font-medium text-sky-700 hover:underline" to={`/content/${c.id}`}>{c.title}</Link>
              {c.is_demo && <> <Badge value="DEMO" tone="amber" /></>}
              {c.topic && <div className="text-xs text-slate-500">{c.topic}</div>}</td>
            <td className="td text-xs">{c.category.replaceAll("_", " ")}</td>
            <td className="td"><Badge value={c.status} />{c.status_reason && <div className="mt-1 max-w-sm text-xs text-slate-500">{c.status_reason}</div>}</td>
            <td className="td text-xs">{c.ai_provider ?? "–"}</td>
            <td className="td text-xs">{fmtDate(c.updated_at)}</td>
          </tr>
        ))}
      </Table>
      {list.data && <Pager total={list.data.total} limit={list.data.limit} offset={offset} onChange={setOffset} />}
    </>
  );
}
