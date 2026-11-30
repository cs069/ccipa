import { useState, type FormEvent } from "react";
import { api, type Page } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, Field, PageHeader, Pager, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

type User = { id: number; email: string; full_name: string; role: string; is_active: boolean; last_login_at: string | null };
type Log = { id: number; actor_type: string; actor_user_id: number | null; action: string; entity_type: string | null; entity_id: string | null; details: Record<string, unknown>; ip_address: string | null; created_at: string };

const ROLES = ["viewer", "editor", "rights_manager", "admin"];

export default function Admin() {
  const { can, me } = useAuth();
  const admin = can();
  const users = useApi<Page<User>>(admin ? "/users?limit=200" : null);
  const [action, setAction] = useState("");
  const [offset, setOffset] = useState(0);
  const logs = useApi<Page<Log>>(admin ? `/audit-logs?limit=50&offset=${offset}${action ? `&action=${encodeURIComponent(action)}` : ""}` : null);
  const act = useAction();
  const [form, setForm] = useState({ email: "", full_name: "", password: "", role: "editor" });
  const [pw, setPw] = useState({ current_password: "", new_password: "" });

  async function addUser(e: FormEvent) {
    e.preventDefault();
    if (await act.run(() => api("/users", "POST", form), "User created.")) { setForm({ email: "", full_name: "", password: "", role: "editor" }); users.reload(); }
  }
  async function patch(u: User, body: Record<string, unknown>) {
    await act.run(() => api(`/users/${u.id}`, "PATCH", body), "Saved.");
    users.reload();
  }
  async function changePassword(e: FormEvent) {
    e.preventDefault();
    const out = await act.run(() => api<{ access_token: string; refresh_token: string }>("/auth/change-password", "POST", pw), "Password changed.");
    if (out) { sessionStorage.setItem("ccipa.tokens", JSON.stringify(out)); setPw({ current_password: "", new_password: "" }); }
  }

  return (
    <>
      <PageHeader title="Users & audit log" subtitle="Roles: admin (everything), rights manager (licences, complaints), editor (sources, scripts, publishing requests), viewer (read-only)." />
      <Alert message={act.message} />
      <form onSubmit={changePassword} className="card mb-5 flex flex-wrap items-end gap-3">
        <div className="w-full text-sm font-semibold">Change my password ({me?.email})</div>
        <Field label="Current"><input className="input" type="password" required value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
        <Field label="New (12+ chars, mixed)"><input className="input" type="password" required value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
        <button className="btn" disabled={act.busy}>Change password</button>
      </form>
      {!admin ? <div className="text-sm text-slate-500">User management and the audit log are admin-only.</div> : (<>
        <form onSubmit={addUser} className="card mb-4 grid gap-3 md:grid-cols-5">
          <Field label="Email"><input className="input" type="email" required value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
          <Field label="Full name"><input className="input" required value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} /></Field>
          <Field label="Initial password"><input className="input" type="password" required value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} /></Field>
          <Field label="Role"><select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></Field>
          <div className="flex items-end"><button className="btn" disabled={act.busy}>Add user</button></div>
        </form>
        <Table head={["Email", "Name", "Role", "Status", "Last login", ""]} empty={users.data?.items.length === 0}>
          {users.data?.items.map((u) => (
            <tr key={u.id}>
              <td className="td">{u.email}</td><td className="td">{u.full_name}</td>
              <td className="td"><select className="input w-40" value={u.role} disabled={u.id === me?.id} onChange={(e) => patch(u, { role: e.target.value })}>{ROLES.map((r) => <option key={r}>{r}</option>)}</select></td>
              <td className="td"><Badge value={u.is_active ? "active" : "disabled"} tone={u.is_active ? "green" : "slate"} /></td>
              <td className="td text-xs">{fmtDate(u.last_login_at)}</td>
              <td className="td">{u.id !== me?.id && <button className="btn-secondary" onClick={() => patch(u, { is_active: !u.is_active })}>{u.is_active ? "Disable" : "Enable"}</button>}</td>
            </tr>
          ))}
        </Table>
        <h2 className="mb-2 mt-6 font-semibold">Audit log</h2>
        <div className="mb-3"><Field label="Action starts with"><input className="input w-64" value={action} placeholder="e.g. licence. or publishing." onChange={(e) => { setAction(e.target.value); setOffset(0); }} /></Field></div>
        <Table head={["When", "Actor", "Action", "Entity", "Details", "IP"]} empty={logs.data?.items.length === 0}>
          {logs.data?.items.map((l) => (
            <tr key={l.id}>
              <td className="td whitespace-nowrap text-xs">{fmtDate(l.created_at)}</td>
              <td className="td text-xs">{l.actor_type}{l.actor_user_id ? ` #${l.actor_user_id}` : ""}</td>
              <td className="td text-xs font-medium">{l.action}</td>
              <td className="td text-xs">{l.entity_type} {l.entity_id}</td>
              <td className="td max-w-md break-all font-mono text-[11px] text-slate-600">{JSON.stringify(l.details)}</td>
              <td className="td text-xs">{l.ip_address}</td>
            </tr>
          ))}
        </Table>
        {logs.data && <Pager total={logs.data.total} limit={logs.data.limit} offset={offset} onChange={setOffset} />}
      </>)}
    </>
  );
}
