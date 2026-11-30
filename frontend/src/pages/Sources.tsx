import { useState, type FormEvent } from "react";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";
import type { Creator } from "./Creators";

type Source = {
  id: number; creator_id: number | null; name: string; source_type: string; url: string;
  config: Record<string, unknown>; default_category: string | null; reliability_score: number;
  is_active: boolean; last_scanned_at: string | null; last_scan_status: string | null;
  last_scan_error: string | null; consecutive_failures: number;
};

export const CATEGORIES = ["interesting_facts", "science_technology", "space_astronomy", "history_geography", "engineering_inventions", "artificial_intelligence", "educational_discoveries", "everyday_phenomena"];

export default function Sources() {
  const { can } = useAuth();
  const list = useApi<Page<Source>>("/sources?limit=200");
  const creators = useApi<Page<Creator>>("/creators?limit=200");
  const act = useAction();
  const [open, setOpen] = useState<"" | "source" | "video">("");
  const [src, setSrc] = useState({ creator_id: "", name: "", source_type: "rss", url: "", default_category: "", reliability_score: "0.5", config: "{}" });
  const [vid, setVid] = useState({ source_id: "", external_id: "", url: "", title_original: "", description_original: "", duration_seconds: "", media_url: "" });

  async function addSource(e: FormEvent) {
    e.preventDefault();
    let config: unknown;
    try { config = JSON.parse(src.config || "{}"); } catch { act.setMessage({ ok: false, text: "Config must be valid JSON" }); return; }
    const body: Record<string, unknown> = { name: src.name, source_type: src.source_type, url: src.url, reliability_score: Number(src.reliability_score), config };
    if (src.creator_id) body.creator_id = Number(src.creator_id);
    if (src.default_category) body.default_category = src.default_category;
    if (await act.run(() => api("/sources", "POST", body), "Source added.")) { setOpen(""); list.reload(); }
  }

  async function addVideo(e: FormEvent) {
    e.preventDefault();
    const body: Record<string, unknown> = { source_id: Number(vid.source_id), external_id: vid.external_id, url: vid.url, title_original: vid.title_original };
    if (vid.description_original) body.description_original = vid.description_original;
    if (vid.duration_seconds) body.duration_seconds = Number(vid.duration_seconds);
    if (vid.media_url) body.media_url = vid.media_url;
    if (await act.run(() => api("/source-videos", "POST", body), "Video registered. It still needs analysis and a verified licence before it can be selected.")) setOpen("");
  }

  async function scan(id: number) {
    const out = await act.run(() => api(`/sources/${id}/scan`, "POST"));
    if (out) act.setMessage({ ok: true, text: `Scan result: ${JSON.stringify(out)}` });
    list.reload();
  }

  const creatorName = (id: number | null) => creators.data?.items.find((c) => c.id === id)?.name ?? "–";

  return (
    <>
      <PageHeader title="Sources" subtitle="Authorised RSS feeds, creator APIs and partner feeds, or manual registration. CCIPA never logs in, solves CAPTCHAs or scrapes behind access controls."
        actions={can("editor") && (<>
          <button className="btn-secondary" onClick={() => setOpen(open === "video" ? "" : "video")}>Register video manually</button>
          <button className="btn" onClick={() => setOpen(open === "source" ? "" : "source")}>Add source</button>
        </>)} />
      <Alert message={act.message} />
      {open === "source" && (
        <form onSubmit={addSource} className="card mb-5 grid gap-3 md:grid-cols-3">
          <Field label="Creator"><select className="input" value={src.creator_id} onChange={(e) => setSrc({ ...src, creator_id: e.target.value })}>
            <option value="">(none / partner feed)</option>{creators.data?.items.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Name *"><input className="input" required value={src.name} onChange={(e) => setSrc({ ...src, name: e.target.value })} /></Field>
          <Field label="Type"><select className="input" value={src.source_type} onChange={(e) => setSrc({ ...src, source_type: e.target.value })}>
            {["rss", "creator_api", "partner_feed", "manual"].map((t) => <option key={t}>{t}</option>)}</select></Field>
          <Field label="URL *"><input className="input" required value={src.url} onChange={(e) => setSrc({ ...src, url: e.target.value })} placeholder="https://" /></Field>
          <Field label="Default category"><select className="input" value={src.default_category} onChange={(e) => setSrc({ ...src, default_category: e.target.value })}>
            <option value="">–</option>{CATEGORIES.map((c) => <option key={c}>{c}</option>)}</select></Field>
          <Field label="Reliability (0–1)"><input className="input" type="number" min="0" max="1" step="0.05" value={src.reliability_score} onChange={(e) => setSrc({ ...src, reliability_score: e.target.value })} /></Field>
          <div className="md:col-span-3"><Field label='Config (JSON), e.g. {"language": "zh", "max_items": 50}'><textarea className="input font-mono" rows={3} value={src.config} onChange={(e) => setSrc({ ...src, config: e.target.value })} /></Field></div>
          <div className="md:col-span-3"><button className="btn" disabled={act.busy}>Save source</button></div>
        </form>
      )}
      {open === "video" && (
        <form onSubmit={addVideo} className="card mb-5 grid gap-3 md:grid-cols-3">
          <Field label="Source *"><select className="input" required value={vid.source_id} onChange={(e) => setVid({ ...vid, source_id: e.target.value })}>
            <option value="">choose…</option>{list.data?.items.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
          <Field label="External ID *"><input className="input" required value={vid.external_id} onChange={(e) => setVid({ ...vid, external_id: e.target.value })} /></Field>
          <Field label="Original URL *"><input className="input" required value={vid.url} onChange={(e) => setVid({ ...vid, url: e.target.value })} /></Field>
          <Field label="Original title *"><input className="input" required value={vid.title_original} onChange={(e) => setVid({ ...vid, title_original: e.target.value })} /></Field>
          <Field label="Duration (seconds)"><input className="input" type="number" value={vid.duration_seconds} onChange={(e) => setVid({ ...vid, duration_seconds: e.target.value })} /></Field>
          <Field label="Licensed media URL (from the creator)"><input className="input" value={vid.media_url} onChange={(e) => setVid({ ...vid, media_url: e.target.value })} /></Field>
          <div className="md:col-span-3"><Field label="Original description"><textarea className="input" rows={2} value={vid.description_original} onChange={(e) => setVid({ ...vid, description_original: e.target.value })} /></Field></div>
          <div className="md:col-span-3"><button className="btn" disabled={act.busy}>Register video</button></div>
        </form>
      )}
      <Alert message={list.error} />
      <Table head={["ID", "Name", "Creator", "Type", "URL", "Last scan", "Status", ""]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((s) => (
          <tr key={s.id}>
            <td className="td">{s.id}</td>
            <td className="td font-medium">{s.name}</td>
            <td className="td">{creatorName(s.creator_id)}</td>
            <td className="td">{s.source_type}</td>
            <td className="td max-w-xs truncate text-xs">{s.url}</td>
            <td className="td text-xs">{fmtDate(s.last_scanned_at)} {s.last_scan_status && <Badge value={s.last_scan_status} tone={s.last_scan_status === "ok" ? "green" : "red"} />}
              {s.last_scan_error && <div className="mt-1 text-red-600">{s.last_scan_error}</div>}</td>
            <td className="td"><Badge value={s.is_active ? "active" : "paused"} tone={s.is_active ? "green" : "slate"} /></td>
            <td className="td">{can("editor") && s.source_type !== "manual" && <button className="btn-secondary" disabled={act.busy} onClick={() => scan(s.id)}>Scan now</button>}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}
