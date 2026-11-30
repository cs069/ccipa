import { useState, type FormEvent } from "react";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Table } from "../components/ui";
import { useAction, useApi } from "../hooks";

export type Creator = {
  id: number; name: string; name_zh: string | null; home_platform: string | null;
  platform_handle: string | null; contact_name: string | null; contact_email: string | null;
  website_url: string | null; reliability_score: number; is_active: boolean;
  source_count: number; verified_licence_count: number; notes: string | null;
};

const EMPTY = { name: "", name_zh: "", home_platform: "", platform_handle: "", contact_name: "", contact_email: "", website_url: "", reliability_score: "0.5", notes: "" };

export default function Creators() {
  const { can } = useAuth();
  const list = useApi<Page<Creator>>("/creators?limit=200");
  const act = useAction();
  const [form, setForm] = useState(EMPTY);
  const [open, setOpen] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const body: Record<string, unknown> = { reliability_score: Number(form.reliability_score) };
    for (const [k, v] of Object.entries(form)) if (k !== "reliability_score" && v.trim()) body[k] = v.trim();
    const ok = await act.run(() => api("/creators", "POST", body), "Creator added. Add a licence before any of their videos can be used.");
    if (ok) { setForm(EMPTY); setOpen(false); list.reload(); }
  }

  async function toggle(c: Creator) {
    await act.run(() => api(`/creators/${c.id}`, "PATCH", { is_active: !c.is_active }));
    list.reload();
  }

  const set = (k: keyof typeof EMPTY) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  return (
    <>
      <PageHeader title="Creators" subtitle="Chinese creators who have granted (or are being asked for) permission. Contact details are used for licence records only."
        actions={can("editor", "rights_manager") && <button className="btn" onClick={() => setOpen(!open)}>{open ? "Close" : "Add creator"}</button>} />
      <Alert message={act.message} />
      {open && (
        <form onSubmit={submit} className="card mb-5 grid gap-3 md:grid-cols-3">
          <Field label="Name (English) *"><input className="input" value={form.name} onChange={set("name")} required /></Field>
          <Field label="Name (Chinese)"><input className="input" value={form.name_zh} onChange={set("name_zh")} /></Field>
          <Field label="Home platform (e.g. bilibili)"><input className="input" value={form.home_platform} onChange={set("home_platform")} /></Field>
          <Field label="Handle"><input className="input" value={form.platform_handle} onChange={set("platform_handle")} /></Field>
          <Field label="Contact name"><input className="input" value={form.contact_name} onChange={set("contact_name")} /></Field>
          <Field label="Contact email"><input className="input" type="email" value={form.contact_email} onChange={set("contact_email")} /></Field>
          <Field label="Website"><input className="input" value={form.website_url} onChange={set("website_url")} placeholder="https://" /></Field>
          <Field label="Reliability (0–1)"><input className="input" type="number" min="0" max="1" step="0.05" value={form.reliability_score} onChange={set("reliability_score")} /></Field>
          <Field label="Notes"><input className="input" value={form.notes} onChange={set("notes")} /></Field>
          <div className="md:col-span-3"><button className="btn" disabled={act.busy}>Save creator</button></div>
        </form>
      )}
      <Alert message={list.error} />
      <Table head={["ID", "Name", "Platform", "Contact", "Reliability", "Sources", "Verified licences", "Status", ""]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((c) => (
          <tr key={c.id}>
            <td className="td">{c.id}</td>
            <td className="td"><div className="font-medium">{c.name}</div><div className="text-xs text-slate-500">{c.name_zh}</div></td>
            <td className="td">{c.home_platform ?? "–"} {c.platform_handle && <span className="text-xs text-slate-500">@{c.platform_handle}</span>}</td>
            <td className="td text-xs">{c.contact_name}<br />{c.contact_email}</td>
            <td className="td">{c.reliability_score.toFixed(2)}</td>
            <td className="td">{c.source_count}</td>
            <td className="td">{c.verified_licence_count ? <Badge value={String(c.verified_licence_count)} tone="green" /> : <Badge value="none" tone="red" />}</td>
            <td className="td"><Badge value={c.is_active ? "active" : "inactive"} tone={c.is_active ? "green" : "slate"} /></td>
            <td className="td">{can("editor", "rights_manager") && <button className="btn-secondary" onClick={() => toggle(c)}>{c.is_active ? "Deactivate" : "Activate"}</button>}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}
