import { useState, type FormEvent } from "react";
import { api, download, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";
import type { Creator } from "./Creators";

type Licence = {
  id: number; creator_id: number; source_id: number | null; source_video_id: number | null;
  reference: string; licence_type: string; status: string; valid_from: string; expires_at: string | null;
  allow_commercial_use: boolean; allow_translation: boolean; allow_editing: boolean;
  allow_derivative_works: boolean; allow_youtube: boolean; allow_facebook: boolean;
  territories_allowed: string[]; territories_excluded: string[]; music_cleared: boolean;
  third_party_footage_cleared: boolean; attribution_required: boolean; attribution_text: string | null;
  has_evidence: boolean; revoked_reason: string | null;
};

const PERMS: [keyof Licence, string][] = [
  ["allow_commercial_use", "Commercial use (monetised channels)"], ["allow_translation", "Translation"],
  ["allow_editing", "Editing"], ["allow_derivative_works", "Derivative works"], ["allow_youtube", "YouTube"],
  ["allow_facebook", "Facebook"], ["music_cleared", "Music cleared"], ["third_party_footage_cleared", "Third-party footage cleared"],
  ["attribution_required", "Attribution required"],
];

const today = () => new Date().toISOString().slice(0, 10);

export default function Licences() {
  const { can } = useAuth();
  const list = useApi<Page<Licence>>("/licences?limit=200");
  const creators = useApi<Page<Creator>>("/creators?limit=200");
  const act = useAction();
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState<Record<string, string | boolean>>({
    creator_id: "", reference: "", licence_type: "written_agreement", valid_from: today(), expires_at: "",
    territories_allowed: "WORLDWIDE", territories_excluded: "", attribution_text: "", evidence_notes: "",
    allow_commercial_use: false, allow_translation: false, allow_editing: false, allow_derivative_works: false,
    allow_youtube: false, allow_facebook: false, music_cleared: false, third_party_footage_cleared: false, attribution_required: true,
  });
  const isRM = can("rights_manager");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const split = (v: string | boolean) => String(v).split(",").map((x) => x.trim().toUpperCase()).filter(Boolean);
    const body: Record<string, unknown> = {
      ...form, creator_id: Number(form.creator_id),
      valid_from: new Date(String(form.valid_from)).toISOString(),
      expires_at: form.expires_at ? new Date(String(form.expires_at)).toISOString() : null,
      territories_allowed: split(form.territories_allowed), territories_excluded: split(form.territories_excluded),
      attribution_text: form.attribution_text || null, evidence_notes: form.evidence_notes || null,
    };
    if (await act.run(() => api("/licences", "POST", body), "Licence saved as PENDING. Upload the signed evidence, then verify it.")) { setOpen(false); list.reload(); }
  }

  async function action(l: Licence, verb: "verify" | "block" | "reopen" | "revoke") {
    let body: unknown;
    if (verb === "block" || verb === "revoke") {
      const reason = window.prompt(`Reason to ${verb} licence ${l.reference}:`);
      if (!reason) return;
      body = { reason };
    }
    await act.run(() => api(`/licences/${l.id}/${verb}`, "POST", body), `Licence ${verb} done.`);
    list.reload();
  }

  async function upload(l: Licence, file: File) {
    const fd = new FormData();
    fd.append("file", file);
    await act.run(() => api(`/licences/${l.id}/evidence`, "POST", fd), "Evidence stored (SHA-256 recorded).");
    list.reload();
  }

  const creatorName = (id: number) => creators.data?.items.find((c) => c.id === id)?.name ?? `#${id}`;
  const set = (k: string) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });

  return (
    <>
      <PageHeader title="Licences" subtitle="Every use must be explicitly granted. Missing or ambiguous permission blocks publishing automatically. A licence needs evidence before it can be verified."
        actions={isRM && <button className="btn" onClick={() => setOpen(!open)}>{open ? "Close" : "Add licence"}</button>} />
      <Alert message={act.message} />
      {open && (
        <form onSubmit={submit} className="card mb-5 grid gap-3 md:grid-cols-3">
          <Field label="Creator *"><select className="input" required value={String(form.creator_id)} onChange={set("creator_id")}>
            <option value="">choose…</option>{creators.data?.items.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
          <Field label="Reference *"><input className="input" required value={String(form.reference)} onChange={set("reference")} placeholder="e.g. AGR-2026-001" /></Field>
          <Field label="Type"><select className="input" value={String(form.licence_type)} onChange={set("licence_type")}>
            {["written_agreement", "partner_contract", "platform_licence", "email_permission", "other"].map((t) => <option key={t}>{t}</option>)}</select></Field>
          <Field label="Valid from *"><input className="input" type="date" required value={String(form.valid_from)} onChange={set("valid_from")} /></Field>
          <Field label="Expires"><input className="input" type="date" value={String(form.expires_at)} onChange={set("expires_at")} /></Field>
          <Field label="Territories allowed (comma, or WORLDWIDE)"><input className="input" value={String(form.territories_allowed)} onChange={set("territories_allowed")} /></Field>
          <Field label="Territories excluded"><input className="input" value={String(form.territories_excluded)} onChange={set("territories_excluded")} /></Field>
          <Field label="Attribution text"><input className="input" value={String(form.attribution_text)} onChange={set("attribution_text")} placeholder="Original by …" /></Field>
          <Field label="Evidence notes"><input className="input" value={String(form.evidence_notes)} onChange={set("evidence_notes")} /></Field>
          <div className="grid gap-1 md:col-span-3 md:grid-cols-3">
            {PERMS.map(([k, label]) => (
              <label key={k} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={Boolean(form[k])} onChange={(e) => setForm({ ...form, [k]: e.target.checked })} /> {label}
              </label>
            ))}
          </div>
          <div className="md:col-span-3"><button className="btn" disabled={act.busy}>Save licence</button></div>
        </form>
      )}
      <Alert message={list.error} />
      <Table head={["Ref", "Creator / scope", "Status", "Validity", "Permissions", "Territories", "Evidence", ""]} empty={list.data?.items.length === 0}>
        {list.data?.items.map((l) => (
          <tr key={l.id}>
            <td className="td"><div className="font-medium">{l.reference}</div><div className="text-xs text-slate-500">{l.licence_type}</div></td>
            <td className="td">{creatorName(l.creator_id)}<div className="text-xs text-slate-500">{l.source_video_id ? `video #${l.source_video_id}` : l.source_id ? `source #${l.source_id}` : "creator-wide"}</div></td>
            <td className="td"><Badge value={l.status} />{l.revoked_reason && <div className="text-xs text-red-600">{l.revoked_reason}</div>}</td>
            <td className="td text-xs">{fmtDate(l.valid_from)}<br />→ {l.expires_at ? fmtDate(l.expires_at) : "open-ended"}</td>
            <td className="td"><div className="flex max-w-xs flex-wrap gap-1">{PERMS.filter(([k]) => l[k]).map(([k, label]) => <Badge key={k} value={label.split(" (")[0]} tone="green" />)}</div></td>
            <td className="td text-xs">{l.territories_allowed.join(", ") || "none"}{l.territories_excluded.length > 0 && <div className="text-red-600">excl. {l.territories_excluded.join(", ")}</div>}</td>
            <td className="td">
              {l.has_evidence ? <button className="btn-secondary" onClick={() => download(`/licences/${l.id}/evidence`, `licence-${l.reference}`)}>Download</button> : <Badge value="missing" tone="red" />}
              {isRM && <input type="file" accept=".pdf,.png,.jpg,.jpeg,.txt,.eml" className="mt-1 block w-40 text-xs" onChange={(e) => e.target.files?.[0] && upload(l, e.target.files[0])} />}
            </td>
            <td className="td whitespace-nowrap">
              {isRM && l.status === "PENDING" && <button className="btn-ok mr-1" onClick={() => action(l, "verify")}>Verify</button>}
              {isRM && l.status === "PENDING" && <button className="btn-secondary mr-1" onClick={() => action(l, "block")}>Block</button>}
              {isRM && l.status === "BLOCKED" && <button className="btn-secondary mr-1" onClick={() => action(l, "reopen")}>Reopen</button>}
              {isRM && ["VERIFIED", "PENDING"].includes(l.status) && <button className="btn-danger" onClick={() => action(l, "revoke")}>Revoke</button>}
            </td>
          </tr>
        ))}
      </Table>
    </>
  );
}
