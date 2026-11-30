import { useState } from "react";
import { Link } from "react-router-dom";
import type { Page } from "../api";
import { download } from "../api";
import { Alert, Badge, PageHeader } from "../components/ui";
import { useApi } from "../hooks";
import { AssetPreview, type Asset } from "./ContentDetail";
import type { Content } from "./ContentList";

function ContentAssets({ c }: { c: Content }) {
  const assets = useApi<Asset[]>(`/content/${c.id}/assets`);
  const list = (assets.data ?? []).filter((a) => !a.asset_metadata.superseded);
  const shown = list.filter((a) => ["rendered_video", "thumbnail_image"].includes(a.asset_type));
  const files = list.filter((a) => ["subtitle_file", "narration_audio"].includes(a.asset_type));
  return (
    <div className="card mb-4">
      <div className="mb-2 flex items-center gap-2">
        <Link className="font-semibold text-sky-700 hover:underline" to={`/content/${c.id}`}>{c.title}</Link>
        <Badge value={c.status} />{c.is_demo && <Badge value="DEMO" tone="amber" />}
      </div>
      <div className="flex flex-wrap items-start gap-4">
        {shown.map((a) => <div key={a.id}><div className="mb-1 text-xs text-slate-500">{a.format} {a.asset_type.replace("_", " ")}</div><AssetPreview a={a} /></div>)}
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        {files.map((a) => (
          <button key={a.id} className="btn-secondary" onClick={() => download(`/media-assets/${a.id}/file?download=true`, `${c.id}-${a.format}-${a.asset_type}.${a.mime_type.includes("vtt") ? "vtt" : a.mime_type.includes("subrip") ? "srt" : "m4a"}`)}>
            {a.format} {a.mime_type.includes("vtt") ? "VTT" : a.mime_type.includes("subrip") ? "SRT" : "narration"}
          </button>
        ))}
        {shown.filter((a) => a.asset_type === "rendered_video").map((a) => (
          <button key={`d${a.id}`} className="btn-secondary" onClick={() => download(`/media-assets/${a.id}/file?download=true`, `${c.id}-${a.format}.mp4`)}>Download {a.format} MP4</button>
        ))}
      </div>
    </div>
  );
}

export default function Media() {
  const [status, setStatus] = useState("all");
  const list = useApi<Page<Content>>(`/content?limit=50${status === "all" ? "" : `&status=${status}`}`);
  const items = (list.data?.items ?? []).filter((c) => ["ready", "publishing", "published"].includes(c.status));
  return (
    <>
      <PageHeader title="Videos & thumbnails" subtitle="Rendered 9:16 shorts and 16:9 long videos built from original graphics, with captions and thumbnails. Source footage is never re-used, cropped or mirrored." />
      <div className="mb-4 flex gap-2">
        {["all", "ready", "publishing", "published"].map((s) => <button key={s} className={s === status ? "btn" : "btn-secondary"} onClick={() => setStatus(s)}>{s}</button>)}
      </div>
      <Alert message={list.error} />
      {items.map((c) => <ContentAssets key={c.id} c={c} />)}
      {list.data && items.length === 0 && <div className="text-sm text-slate-500">No rendered content yet.</div>}
    </>
  );
}
