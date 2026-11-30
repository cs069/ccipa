import { useState, type FormEvent } from "react";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

type Complaint = {
  id: number; source_video_id: number | null; content_id: number | null; status: string; emergency: boolean;
  complainant_name: string; complainant_email: string | null; complainant_organisation: string | null;
  received_via: string; platform_reference: string | null; claim_details: string; received_at: string;
  resolved_at: string | null; resolution_notes: string | null;
};

export default function Complaints() {
  const { can } = useAuth();
  const list = useApi<Page<Complaint>>("/complaints?limit=200");
  const act = useAction();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ content_id: "", source_video_id: "", complainant_name: "", complainant_email: "", complainant_organisation: "", received_via: "email", platform_reference: "", claim_details: "", emergency: false });
  const isRM = can("rights_manager");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const body: Record<string, unknown> = { complainant_name: form.complainant_name, received_via: form.received_via, claim_details: form.claim_details, emergency: form.emergency };
    for (const k of ["complainant_email", "complainant_organisation", "platform_reference"] as const) if (form[k]) body[k] = form[k];
    if (form.content_id) body.content_id = Number(form.content_id);
    if (form.source_video_id) body.source_video_id = Number(form.source_video_id);
    if (await act.run(() => api("/complaints", "POST", body), form.emergency ? "Complaint logged and emergency takedown started." : "Complaint logged. Queued uploads for this content are blocked.")) { setOpen(false); list.reload(); }
  }

  async function action(c: Complaint, verb: string) {
    let body: unknown;
    if (["uphold", "reject", "withdraw"].includes(verb)) {
      const notes = window.prompt(`Notes for "${verb}":`);
      if (!notes) return;
      body = verb === "uphold" ? { notes, delete_uploads: window.confirm("Delete the uploads permanently? (Cancel = make them private, reversible)") } : { notes };
    }
    const out = await act.run(() => api(`/complaints/${c.id}/${verb}`, "POST", body));
    if (out) act.setMessage({ ok: true, text: `${verb}: ${JSON.stringify(out).slice(0, 300)}` });
    list.reload();
  }

  return (
    <>
      <PageHeader title="Complaints & takedowns" subtitle="Copyright complaints block queued uploads immediately. Emergency takedown makes live uploads private; upholding can delete them. Platforms without a connected client are flagged for manual removal."
        actions={isRM && <button className="btn" onClick={() => setOpen(!open)}>{open ? "Close" : "Log complaint"}</button>} />
      <Alert message={act.message} />
      {open && (
        <form onSubmit={submit} className="card mb-5 grid gap-3 md:grid-cols-3">
          <Field label="Content ID"><input className="input" value={form.content_id} onChange={(e) => setForm({ ...form, content_id: e.target.value })} /></Field>
          <Field label="or Source video ID"><input className="input" value={form.source_video_id} onChange={(e) => setForm({ ...form, source_video_id: e.target.value })} /></Field>
          <Field label="Received via"><select className="input" value={form.received_via} onChange={(e) => setForm({ ...form, received_via: e.target.value })}>
            {["email", "platform", "form", "other"].map((v) => <option key={v}>{v}</option>)}</select></Field>
          <Field label="Complainant *"><input className="input" required value={form.complainant_name} onChange={(e) => setForm({ ...form, complainant_name: e.target.value })} /></Field>
          <Field label="Email"><input className="input" type="email" value={form.complainant_email} onChange={(e) => setForm({ ...form, complainant_email: e.target.value })} /></Field>
          <Field label="Organisation"><input className="input" value={form.complainant_organisation} onChange={(e) => setForm({ ...form, complainant_organisation: e.target.value })} /></Field>
          <Field label="Platform reference"><input className="input" value={form.platform_reference} onChange={(e) => setForm({ ...form, platform_reference: e.target.value })} /></Field>
          <div className="md:col-span-3"><Field label="Claim details *"><textarea className="input" rows={3} required value={form.claim_details} onChange={(e) => setForm({ ...form, claim_details: e.target.value })} /></Field></div>
          <label className="flex items-center gap-2 text-sm md:col-span-3"><input type="checkbox" checked={form.emergency} onChange={(e) => setForm({ ...form, emergency: e.target.checked })} /> Emergency: make live uploads private immediately</label>
          <div className="md:col-span-3"><button className="btn" disabled={act.busy}>Save complaint</button></div>
        </form>
      )}
      <Alert message={list.error} />
      <Table head={["ID", "Received", "Complainant", "Target", "Claim", "Status", ""]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((c) => (
          <tr key={c.id}>
            <td className="td">{c.id} {c.emergency && <Badge value="emergency" tone="red" />}</td>
            <td className="td text-xs">{fmtDate(c.received_at)}<div>{c.received_via}</div></td>
            <td className="td">{c.complainant_name}<div className="text-xs text-slate-500">{c.complainant_organisation}</div></td>
            <td className="td text-xs">{c.content_id ? `content #${c.content_id}` : ""} {c.source_video_id ? `video #${c.source_video_id}` : ""}</td>
            <td className="td max-w-sm text-xs">{c.claim_details}{c.resolution_notes && <div className="mt-1 text-slate-500">Resolution: {c.resolution_notes}</div>}</td>
            <td className="td"><Badge value={c.status} /></td>
            <td className="td whitespace-nowrap">
              {isRM && ["open", "under_review"].includes(c.status) && (<>
                <button className="btn-danger mb-1 mr-1" onClick={() => action(c, "emergency-takedown")}>Emergency takedown</button>
                {c.status === "open" && <button className="btn-secondary mb-1 mr-1" onClick={() => action(c, "review")}>Start review</button>}
                <button className="btn-secondary mb-1 mr-1" onClick={() => action(c, "uphold")}>Uphold</button>
                <button className="btn-secondary mb-1 mr-1" onClick={() => action(c, "reject")}>Reject</button>
                <button className="btn-secondary mb-1" onClick={() => action(c, "withdraw")}>Withdrawn</button>
              </>)}
            </td>
          </tr>
        ))}
      </Table>
    </>
  );
}
