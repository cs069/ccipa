import { Link } from "react-router-dom";
import { Alert, Badge, PageHeader, Stat, Table, fmtDate } from "../components/ui";
import { useApi } from "../hooks";

type Overview = {
  day: string; timezone: string; daily_limit: number; selected_today: number;
  source_videos: Record<string, number>; content: Record<string, number>;
  publishing_jobs: Record<string, number>; licences: Record<string, number>;
  awaiting_review: number; open_complaints: number; manual_takedowns: number;
  licences_expiring_30d: number; rights_blocked_videos: number;
  upcoming_jobs: { id: number; target: string; title: string; privacy: string; scheduled_at: string; status: string }[];
  settings: Record<string, string | boolean>;
};

function Counts({ title, data }: { title: string; data: Record<string, number> }) {
  const entries = Object.entries(data).filter(([, v]) => v > 0);
  return (
    <div className="card">
      <div className="mb-2 text-sm font-semibold">{title}</div>
      {entries.length === 0 ? <div className="text-sm text-slate-400">None</div> : (
        <div className="flex flex-wrap gap-2">
          {entries.map(([k, v]) => <span key={k} className="flex items-center gap-1 text-sm"><Badge value={k} /> {v}</span>)}
        </div>
      )}
    </div>
  );
}

export default function OverviewPage() {
  const { data, error } = useApi<Overview>("/dashboard/overview");
  if (error) return <Alert message={error} />;
  if (!data) return <div className="text-slate-500">Loading…</div>;
  const s = data.settings;
  return (
    <>
      <PageHeader title="Overview" subtitle={`Today (${data.day}, ${data.timezone}). Correctness, rights compliance and accuracy come before the daily target.`} />
      <div className="mb-4 flex flex-wrap gap-2 text-sm">
        <Badge value={`publishing: ${s.publishing_mode}`} tone={s.publishing_mode === "sandbox" ? "amber" : "blue"} />
        <Badge value={s.allow_public_publishing ? "public publishing ON" : "public publishing OFF (private uploads only)"} tone={s.allow_public_publishing ? "green" : "slate"} />
        <Badge value={`AI: ${s.ai_provider}`} tone={s.ai_provider === "demo" ? "amber" : s.ai_provider === "none" ? "red" : "blue"} />
        <Badge value={s.require_script_review ? "human script review ON" : "script review OFF"} tone={s.require_script_review ? "green" : "amber"} />
      </div>
      <div className="mb-5 grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <Stat label="Selected today" value={`${data.selected_today} / ${data.daily_limit}`} />
        <Stat label="Awaiting review" value={<Link to="/content" className="hover:underline">{data.awaiting_review}</Link>} tone={data.awaiting_review ? "amber" : undefined} />
        <Stat label="Open complaints" value={<Link to="/complaints" className="hover:underline">{data.open_complaints}</Link>} tone={data.open_complaints ? "red" : undefined} />
        <Stat label="Manual takedowns" value={data.manual_takedowns} tone={data.manual_takedowns ? "red" : undefined} />
        <Stat label="Licences expiring ≤30d" value={data.licences_expiring_30d} tone={data.licences_expiring_30d ? "amber" : undefined} />
        <Stat label="Rights-blocked videos" value={data.rights_blocked_videos} />
      </div>
      <div className="mb-5 grid gap-3 md:grid-cols-2">
        <Counts title="Source videos" data={data.source_videos} />
        <Counts title="Content" data={data.content} />
        <Counts title="Licences" data={data.licences} />
        <Counts title="Publishing jobs" data={data.publishing_jobs} />
      </div>
      <h2 className="mb-2 font-semibold">Upcoming uploads</h2>
      <Table head={["When", "Target", "Title", "Privacy", "Status"]} empty={data.upcoming_jobs.length === 0}>
        {data.upcoming_jobs.map((j) => (
          <tr key={j.id}>
            <td className="td">{fmtDate(j.scheduled_at)}</td>
            <td className="td">{j.target.replace("_", " ")}</td>
            <td className="td">{j.title}</td>
            <td className="td"><Badge value={j.privacy} /></td>
            <td className="td"><Badge value={j.status} /></td>
          </tr>
        ))}
      </Table>
    </>
  );
}
