import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, blobUrl } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";
import type { Content } from "./ContentList";

type Script = {
  id: number; format: "short" | "long"; version: number; status: string; title: string; hook: string;
  body: string; conclusion: string; scene_plan: { narration: string; visual: string }[];
  description: string | null; tags: string[]; word_count: number; estimated_duration_seconds: number | null;
  source_similarity: number | null; model: string | null; prompt_version: string | null;
  review_notes: string | null; reviewed_at: string | null; created_at: string;
};
type Check = {
  id: number; script_id: number | null; claim: string; verdict: string; confidence: number;
  explanation: string | null; references: { title?: string; url?: string; publisher?: string; reachable?: boolean; score?: number; demo?: boolean }[];
  overridden_by_id: number | null;
};
type Detail = Content & {
  source_transcript_zh: string | null; source_translation_en: string | null;
  key_facts: { claim: string; importance: string; questionable: boolean }[];
  scripts: Script[]; fact_checks: Check[];
};
export type Asset = {
  id: number; asset_type: string; format: string | null; mime_type: string; size_bytes: number;
  duration_seconds: number | null; width: number | null; height: number | null; created_at: string;
  asset_metadata: Record<string, unknown>; content_id: number | null;
};

function ScriptCard({ s, checks, onChanged }: { s: Script; checks: Check[]; onChanged: () => void }) {
  const { can, me } = useAuth();
  const act = useAction();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(s.title);
  const [scenes, setScenes] = useState(s.scene_plan);
  const [description, setDescription] = useState(s.description ?? "");
  const failing = checks.filter((c) => ["unsupported", "misleading"].includes(c.verdict));
  const isDraft = s.status === "draft";

  async function approve() {
    let override: string | undefined;
    if (failing.length) {
      if (me?.role !== "admin") { act.setMessage({ ok: false, text: "Failed claims: only an admin can override, or edit the script." }); return; }
      override = window.prompt("Some claims failed fact-checking. Give the reason for overriding (min 10 characters):") ?? undefined;
      if (!override) return;
    }
    await act.run(() => api(`/scripts/${s.id}/approve`, "POST", { override_reason: override }), "Approved.");
    onChanged();
  }
  async function reject() {
    const notes = window.prompt("Why reject this script? (it will be rewritten at the next prepare run)");
    if (!notes) return;
    await act.run(() => api(`/scripts/${s.id}/reject`, "POST", { notes }), "Rejected.");
    onChanged();
  }
  async function save() {
    const ok = await act.run(() => api(`/scripts/${s.id}`, "PATCH", { title, scenes, description }), "Saved as a new version. It will be fact-checked again.");
    if (ok) { setEditing(false); onChanged(); }
  }

  return (
    <div className="card">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">{s.format === "short" ? "SHORT (9:16)" : "LONG (16:9)"} · v{s.version}</h3>
        <Badge value={s.status} />
        <span className="text-xs text-slate-500">{s.word_count} words · ~{s.estimated_duration_seconds}s · similarity to source {s.source_similarity != null ? `${Math.round(s.source_similarity * 100)}%` : "–"} · {s.model}</span>
      </div>
      <Alert message={act.message} />
      {s.review_notes && <div className="mb-2 rounded bg-amber-50 px-2 py-1 text-xs text-amber-800">{s.review_notes}</div>}
      {editing ? (
        <div className="space-y-2">
          <Field label="Title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} maxLength={100} /></Field>
          {scenes.map((sc, i) => (
            <div key={i} className="grid gap-2 md:grid-cols-3">
              <textarea className="input md:col-span-2" rows={2} value={sc.narration} onChange={(e) => setScenes(scenes.map((x, j) => (j === i ? { ...x, narration: e.target.value } : x)))} />
              <input className="input" value={sc.visual} onChange={(e) => setScenes(scenes.map((x, j) => (j === i ? { ...x, visual: e.target.value } : x)))} />
            </div>
          ))}
          <Field label="Platform description"><textarea className="input" rows={3} value={description} onChange={(e) => setDescription(e.target.value)} /></Field>
          <div className="flex gap-2"><button className="btn" disabled={act.busy} onClick={save}>Save new version</button><button className="btn-secondary" onClick={() => setEditing(false)}>Cancel</button></div>
        </div>
      ) : (
        <>
          <div className="mb-1 font-medium">{s.title}</div>
          <ol className="mb-2 list-decimal space-y-1 pl-5 text-sm">
            {s.scene_plan.map((sc, i) => <li key={i}>{sc.narration} <span className="text-xs text-slate-400">[{sc.visual}]</span></li>)}
          </ol>
          <div className="mb-2 whitespace-pre-wrap rounded bg-slate-50 p-2 text-xs text-slate-600">{s.description}</div>
          <div className="mb-3 flex flex-wrap gap-1">{s.tags.map((t) => <Badge key={t} value={`#${t}`} />)}</div>
        </>
      )}
      <h4 className="mb-1 mt-3 text-sm font-semibold">Fact-check ({checks.length} claims)</h4>
      <ul className="space-y-2 text-sm">
        {checks.map((c) => (
          <li key={c.id} className="rounded border border-slate-100 p-2">
            <div className="flex items-start gap-2"><Badge value={c.verdict} /><span className="flex-1">{c.claim}</span><span className="text-xs text-slate-400">{Math.round(c.confidence * 100)}%</span></div>
            {c.explanation && <div className="mt-1 text-xs text-slate-600">{c.explanation}</div>}
            <ul className="mt-1 text-xs">
              {c.references.map((r, i) => (
                <li key={i}>
                  {r.reachable ? "✔" : "✘"} <a className="text-sky-700 hover:underline" href={r.url} target="_blank" rel="noreferrer noopener">{r.title || r.url}</a>
                  {" "}<span className="text-slate-400">{r.publisher} {r.score != null && `· reliability ${r.score}`} {r.demo && "· demo"}</span>
                </li>
              ))}
            </ul>
            {c.overridden_by_id && <div className="text-xs text-amber-700">Overridden by admin #{c.overridden_by_id}</div>}
          </li>
        ))}
      </ul>
      {can("editor") && isDraft && !editing && (
        <div className="mt-3 flex gap-2">
          <button className="btn-ok" disabled={act.busy || checks.length === 0} onClick={approve}>Approve</button>
          <button className="btn-secondary" disabled={act.busy} onClick={() => setEditing(true)}>Edit</button>
          <button className="btn-danger" disabled={act.busy} onClick={reject}>Reject</button>
        </div>
      )}
    </div>
  );
}

export function AssetPreview({ a }: { a: Asset }) {
  const [url, setUrl] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let current: string | null = null;
    if (!["rendered_video", "thumbnail_image"].includes(a.asset_type)) return;
    blobUrl(`/media-assets/${a.id}/file`).then((u) => { current = u; setUrl(u); }).catch((e) => setErr(e.message));
    return () => { if (current) URL.revokeObjectURL(current); };
  }, [a.id, a.asset_type]);
  if (err) return <div className="text-xs text-red-600">{err}</div>;
  if (!url) return <div className="text-xs text-slate-400">loading…</div>;
  const vertical = (a.height ?? 0) > (a.width ?? 0);
  if (a.asset_type === "rendered_video") return <video controls src={url} className={vertical ? "h-96 rounded bg-black" : "w-full max-w-xl rounded bg-black"} />;
  return <img src={url} alt="thumbnail" className={vertical ? "h-64 rounded" : "w-full max-w-sm rounded"} />;
}

export default function ContentDetail() {
  const { id } = useParams();
  const { can } = useAuth();
  const detail = useApi<Detail>(`/content/${id}`);
  const assets = useApi<Asset[]>(`/content/${id}/assets`);
  const act = useAction();
  const [voice, setVoice] = useState("");
  const [speed, setSpeed] = useState("1.0");

  const d = detail.data;
  useEffect(() => { if (d) { setVoice(d.narration_voice ?? ""); setSpeed(String(d.narration_speed)); } }, [d]);
  if (detail.error) return <Alert message={detail.error} />;
  if (!d) return <div className="text-slate-500">Loading…</div>;

  const current = ["short", "long"].map((f) => d.scripts.filter((s) => s.format === f && s.status !== "superseded").slice(-1)[0]).filter(Boolean) as Script[];
  const reload = () => { detail.reload(); assets.reload(); };

  async function saveNarration() {
    await act.run(() => api(`/content/${d!.id}/narration`, "PATCH", { narration_voice: voice || null, narration_speed: Number(speed) }), "Narration settings saved.");
    reload();
  }
  async function simple(path: string, msg: string, body?: unknown) {
    const out = await act.run(() => api(path, "POST", body), msg);
    reload();
    return out;
  }

  const videos = (assets.data ?? []).filter((a) => ["rendered_video", "thumbnail_image"].includes(a.asset_type) && !a.asset_metadata.superseded);

  return (
    <>
      <PageHeader title={d.title} subtitle={<><Link className="text-sky-700 hover:underline" to="/content">← all content</Link> · source video #{d.source_video_id} · licence #{d.licence_id ?? "–"} · {d.category.replaceAll("_", " ")}</>}
        actions={<>
          <Badge value={d.status} />{d.is_demo && <Badge value="DEMO – sandbox only, never published for real" tone="amber" />}
          {can("editor") && ["failed", "fact_check_failed"].includes(d.status) && <button className="btn-secondary" onClick={() => simple(`/content/${d.id}/retry`, "Queued for a fresh attempt.")}>Retry</button>}
          {can("editor") && ["ready", "failed"].includes(d.status) && <button className="btn-secondary" onClick={() => simple(`/content/${d.id}/rerender`, "Will be rendered again at the next render run.")}>Re-render</button>}
          {can("editor") && ["ready", "publishing", "published"].includes(d.status) && <button className="btn" onClick={() => simple(`/content/${d.id}/publish`, "Uploads scheduled (private by default). See Publishing queue.", {})}>Schedule publishing</button>}
        </>} />
      <Alert message={act.message} />
      {d.status_reason && <div className="mb-4 rounded bg-slate-100 px-3 py-2 text-sm">{d.status_reason}</div>}
      <div className="mb-5 grid gap-4 lg:grid-cols-3">
        <div className="card lg:col-span-2">
          <h3 className="mb-1 font-semibold">Source (licensed) – translation</h3>
          <p className="max-h-48 overflow-auto whitespace-pre-wrap text-sm text-slate-700">{d.source_translation_en ?? "Not translated yet."}</p>
          <details className="mt-2 text-xs text-slate-500"><summary className="cursor-pointer">Original transcript</summary><p className="whitespace-pre-wrap">{d.source_transcript_zh}</p></details>
        </div>
        <div className="card">
          <h3 className="mb-1 font-semibold">Key facts</h3>
          <ul className="space-y-1 text-sm">{d.key_facts.map((f, i) => <li key={i} className={f.questionable ? "text-red-700 line-through" : ""}>{f.claim} <span className="text-xs text-slate-400">({f.questionable ? "questionable – excluded" : f.importance})</span></li>)}</ul>
          <h3 className="mb-1 mt-4 font-semibold">Attribution</h3>
          <p className="text-sm">{d.attribution_text}</p>
          {can("editor") && (
            <div className="mt-4 space-y-2">
              <h3 className="font-semibold">Narration</h3>
              <Field label="Voice"><select className="input" value={voice} onChange={(e) => setVoice(e.target.value)}><option value="">default</option><option value="female">female</option><option value="male">male</option></select></Field>
              <Field label="Speed"><input className="input" type="number" step="0.05" min="0.5" max="2" value={speed} onChange={(e) => setSpeed(e.target.value)} /></Field>
              <button className="btn-secondary" onClick={saveNarration}>Save narration settings</button>
            </div>
          )}
        </div>
      </div>
      <div className="mb-5 grid gap-4 xl:grid-cols-2">
        {current.map((s) => <ScriptCard key={s.id} s={s} checks={d.fact_checks.filter((c) => c.script_id === s.id)} onChanged={reload} />)}
        {current.length === 0 && <div className="text-sm text-slate-500">No scripts yet: they are written at the prepare stage.</div>}
      </div>
      <h2 className="mb-2 font-semibold">Rendered videos and thumbnails</h2>
      <div className="grid gap-4 md:grid-cols-2">
        {videos.map((a) => (
          <div key={a.id} className="card">
            <div className="mb-2 text-xs text-slate-500">{a.asset_type.replace("_", " ")} · {a.format} · {a.width}×{a.height} {a.duration_seconds ? `· ${a.duration_seconds.toFixed(1)}s` : ""} · {fmtDate(a.created_at)}</div>
            <AssetPreview a={a} />
          </div>
        ))}
        {videos.length === 0 && <div className="text-sm text-slate-500">Nothing rendered yet.</div>}
      </div>
      <details className="mt-5 text-sm"><summary className="cursor-pointer text-slate-500">Older script versions ({d.scripts.length - current.length})</summary>
        <ul className="mt-2 text-xs">{d.scripts.filter((s) => !current.includes(s)).map((s) => <li key={s.id}>{s.format} v{s.version} <Badge value={s.status} /> {s.review_notes}</li>)}</ul>
      </details>
    </>
  );
}
