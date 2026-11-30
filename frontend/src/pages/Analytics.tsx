import { useState } from "react";
import { api, download } from "../api";
import { useAuth } from "../auth";
import { Alert, Field, PageHeader, Stat, Table } from "../components/ui";
import { useAction, useApi } from "../hooks";

type Totals = Record<string, number>;
type Summary = {
  start: string; end: string; totals: Totals; platforms: Record<string, Totals>;
  series: { date: string; youtube_views: number; facebook_views: number; engagement: number }[];
  published_in_period: number;
  top_videos: (Totals & { job_id: number; title: string; target: string | null; url: string | null })[];
};

const iso = (d: Date) => d.toISOString().slice(0, 10);

function Chart({ series }: { series: Summary["series"] }) {
  const W = 800, H = 220, P = 32;
  const max = Math.max(1, ...series.map((s) => Math.max(s.youtube_views, s.facebook_views)));
  const x = (i: number) => P + (i * (W - 2 * P)) / Math.max(1, series.length - 1);
  const y = (v: number) => H - P - (v * (H - 2 * P)) / max;
  const line = (k: "youtube_views" | "facebook_views") => series.map((s, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(s[k]).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="h-56 w-full" role="img" aria-label="Daily views by platform">
      {[0, 0.5, 1].map((f) => <g key={f}><line x1={P} x2={W - P} y1={y(max * f)} y2={y(max * f)} stroke="#e2e8f0" /><text x={4} y={y(max * f) + 4} fontSize="10" fill="#64748b">{Math.round(max * f)}</text></g>)}
      <path d={line("youtube_views")} fill="none" stroke="#dc2626" strokeWidth="2" />
      <path d={line("facebook_views")} fill="none" stroke="#2563eb" strokeWidth="2" />
      {series.length > 0 && <><text x={P} y={H - 8} fontSize="10" fill="#64748b">{series[0].date}</text><text x={W - P - 60} y={H - 8} fontSize="10" fill="#64748b">{series[series.length - 1].date}</text></>}
      <g fontSize="11"><rect x={W - 190} y={6} width={10} height={10} fill="#dc2626" /><text x={W - 176} y={15}>YouTube views</text><rect x={W - 90} y={6} width={10} height={10} fill="#2563eb" /><text x={W - 76} y={15}>Facebook views</text></g>
    </svg>
  );
}

export default function Analytics() {
  const { can } = useAuth();
  const [end, setEnd] = useState(iso(new Date()));
  const [start, setStart] = useState(iso(new Date(Date.now() - 29 * 86400000)));
  const [month, setMonth] = useState(new Date().toISOString().slice(0, 7));
  const summary = useApi<Summary>(`/analytics/summary?start=${start}&end=${end}`);
  const act = useAction();
  const t = summary.data?.totals;

  async function collect() {
    const out = await act.run(() => api("/analytics/collect", "POST", {}));
    if (out) act.setMessage({ ok: true, text: JSON.stringify(out) });
    summary.reload();
  }

  return (
    <>
      <PageHeader title="Analytics & reports" subtitle="Daily metrics from the YouTube Analytics API and Facebook video insights, collected at 23:30. Sandbox uploads get synthetic numbers."
        actions={<>
          {can() && <button className="btn-secondary" disabled={act.busy} onClick={collect}>Collect now</button>}
          <button className="btn-secondary" onClick={() => download(`/analytics/summary?start=${start}&end=${end}&format=csv`, `ccipa-${start}-${end}.csv`)}>Export CSV</button>
        </>} />
      <Alert message={act.message} />
      <div className="card mb-4 flex flex-wrap items-end gap-3">
        <Field label="From"><input className="input" type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
        <Field label="To"><input className="input" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
        <div className="ml-auto flex items-end gap-2">
          <Field label="Monthly report"><input className="input" type="month" value={month} onChange={(e) => setMonth(e.target.value)} /></Field>
          <button className="btn-secondary" onClick={() => download(`/analytics/monthly?month=${month}&format=csv`, `ccipa-monthly-${month}.csv`)}>Download</button>
        </div>
      </div>
      <Alert message={summary.error} />
      {t && (
        <>
          <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
            <Stat label="Views" value={t.views.toLocaleString()} />
            <Stat label="Likes" value={t.likes.toLocaleString()} />
            <Stat label="Comments" value={t.comments.toLocaleString()} />
            <Stat label="Shares" value={t.shares.toLocaleString()} />
            <Stat label="Watch time (min)" value={t.watch_time_minutes.toLocaleString()} />
            <Stat label="Subscribers / followers" value={`${t.subscribers_gained} / ${t.followers_gained}`} />
            <Stat label="Published in period" value={summary.data!.published_in_period} />
          </div>
          <div className="card mb-4"><Chart series={summary.data!.series} /></div>
          <div className="mb-4 grid gap-3 md:grid-cols-2">
            {Object.entries(summary.data!.platforms).map(([p, m]) => (
              <div key={p} className="card"><div className="mb-1 font-semibold capitalize">{p}</div>
                <div className="text-sm text-slate-600">{m.views} views · {m.likes} likes · {m.comments} comments · {m.shares} shares{p === "facebook" ? ` · reach ${m.reach}` : ""}</div></div>
            ))}
          </div>
          <h2 className="mb-2 font-semibold">Top videos</h2>
          <Table head={["Title", "Target", "Views", "Likes", "Comments", "Shares", "Link"]} empty={summary.data!.top_videos.length === 0}>
            {summary.data!.top_videos.map((v) => (
              <tr key={v.job_id}>
                <td className="td">{v.title}</td><td className="td text-xs">{v.target}</td><td className="td">{v.views}</td>
                <td className="td">{v.likes}</td><td className="td">{v.comments}</td><td className="td">{v.shares}</td>
                <td className="td text-xs">{v.url?.startsWith("http") ? <a className="text-sky-700 hover:underline" href={v.url} target="_blank" rel="noreferrer noopener">open</a> : v.url}</td>
              </tr>
            ))}
          </Table>
        </>
      )}
    </>
  );
}
