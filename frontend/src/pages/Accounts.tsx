import { api } from "../api";
import { useAuth } from "../auth";
import { Alert, Badge, PageHeader, Table, fmtDate } from "../components/ui";
import { useAction, useApi } from "../hooks";

type Account = {
  id: number; platform: string; external_account_id: string; display_name: string; is_active: boolean;
  public_publishing_enabled: boolean; default_privacy: string; territory: string | null;
  token_expires_at: string | null; scopes: string[]; last_error: string | null; created_at: string;
};

export default function Accounts() {
  const { can } = useAuth();
  const list = useApi<Account[]>("/platform-accounts");
  const overview = useApi<{ settings: Record<string, string | boolean> }>("/dashboard/overview");
  const act = useAction();
  const admin = can();
  const sandbox = overview.data?.settings.publishing_mode === "sandbox";

  async function connect(platform: string) {
    const out = await act.run(() => api<{ authorization_url: string }>(`/oauth/${platform}/start`));
    if (out) window.open(out.authorization_url, "_blank", "noopener");
  }
  async function patch(a: Account, body: Record<string, unknown>) {
    if (body.public_publishing_enabled && !window.confirm(`Allow PUBLIC uploads on "${a.display_name}"? Public uploads also need ALLOW_PUBLIC_PUBLISHING=true and a worldwide licence.`)) return;
    await act.run(() => api(`/platform-accounts/${a.id}`, "PATCH", body), "Saved.");
    list.reload();
  }

  return (
    <>
      <PageHeader title="Channels & Pages" subtitle="Connected through the official OAuth consent screens only: CCIPA never asks for passwords or uses browser cookies. Tokens are encrypted at rest."
        actions={admin && (<>
          <button className="btn" onClick={() => connect("youtube")}>Connect YouTube channel</button>
          <button className="btn" onClick={() => connect("facebook")}>Connect Facebook Page</button>
          {sandbox && <button className="btn-secondary" onClick={async () => { await act.run(() => api("/platform-accounts/sandbox", "POST"), "Sandbox accounts ready."); list.reload(); }}>Create sandbox accounts</button>}
        </>)} />
      {sandbox && <Alert message={{ ok: true, text: "Sandbox mode: uploads go to an offline stand-in. Nothing reaches YouTube or Facebook." }} />}
      <Alert message={act.message} />
      <Alert message={list.error} />
      <Table head={["Platform", "Name", "Status", "Default privacy", "Public allowed", "Territory", "Token", ""]} empty={list.data?.length === 0}>
        {list.data?.map((a) => (
          <tr key={a.id}>
            <td className="td">{a.platform}</td>
            <td className="td"><div className="font-medium">{a.display_name}</div><div className="text-xs text-slate-500">{a.external_account_id}</div>{a.last_error && <div className="text-xs text-red-700">{a.last_error}</div>}</td>
            <td className="td"><Badge value={a.is_active ? "active" : "disabled"} tone={a.is_active ? "green" : "slate"} /></td>
            <td className="td">{admin ? (
              <select className="input w-28" value={a.default_privacy} onChange={(e) => patch(a, { default_privacy: e.target.value })}>
                <option>private</option><option>unlisted</option><option>public</option></select>) : <Badge value={a.default_privacy} />}</td>
            <td className="td"><Badge value={a.public_publishing_enabled ? "yes" : "no"} tone={a.public_publishing_enabled ? "green" : "slate"} /></td>
            <td className="td">{a.territory ?? "–"}</td>
            <td className="td text-xs">{a.token_expires_at ? `expires ${fmtDate(a.token_expires_at)}` : "long-lived / refreshable"}</td>
            <td className="td whitespace-nowrap">{admin && (<>
              <button className="btn-secondary mr-1" onClick={() => patch(a, { is_active: !a.is_active })}>{a.is_active ? "Disable" : "Enable"}</button>
              <button className={a.public_publishing_enabled ? "btn-secondary" : "btn-danger"} onClick={() => patch(a, { public_publishing_enabled: !a.public_publishing_enabled })}>{a.public_publishing_enabled ? "Disallow public" : "Allow public"}</button>
            </>)}</td>
          </tr>
        ))}
      </Table>
    </>
  );
}
