import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth";

const NAV: { to: string; label: string; section?: string }[] = [
  { to: "/", label: "Overview" },
  { to: "/discovery", label: "Discovery", section: "Sourcing" },
  { to: "/creators", label: "Creators" },
  { to: "/sources", label: "Sources" },
  { to: "/licences", label: "Licences", section: "Rights" },
  { to: "/rights", label: "Rights checks" },
  { to: "/complaints", label: "Complaints & takedowns" },
  { to: "/content", label: "Content & review", section: "Production" },
  { to: "/media", label: "Videos & thumbnails" },
  { to: "/publishing", label: "Publishing queue", section: "Publishing" },
  { to: "/accounts", label: "Channels & Pages" },
  { to: "/analytics", label: "Analytics & reports" },
  { to: "/admin", label: "Users & audit log", section: "Admin" },
];

export default function Layout() {
  const { me, logout } = useAuth();
  return (
    <div className="flex min-h-screen">
      <aside className="w-60 shrink-0 bg-slate-900 text-slate-200">
        <div className="px-4 py-4">
          <div className="text-lg font-bold text-white">CCIPA</div>
          <div className="text-xs text-slate-400">Content Intelligence & Publishing</div>
        </div>
        <nav className="px-2 pb-6">
          {NAV.map((n) => (
            <div key={n.to}>
              {n.section && <div className="mt-4 px-2 pb-1 text-[10px] font-semibold uppercase tracking-widest text-slate-500">{n.section}</div>}
              <NavLink
                to={n.to}
                end={n.to === "/"}
                className={({ isActive }) => `block rounded px-2 py-1.5 text-sm ${isActive ? "bg-slate-700 text-white" : "hover:bg-slate-800"}`}
              >
                {n.label}
              </NavLink>
            </div>
          ))}
        </nav>
      </aside>
      <div className="flex-1">
        <header className="flex items-center justify-end gap-3 border-b border-slate-200 bg-white px-6 py-2 text-sm">
          <span className="text-slate-600">{me?.full_name} · <span className="font-medium">{me?.role.replace("_", " ")}</span></span>
          <a className="btn-secondary" href="/docs" target="_blank" rel="noreferrer">API docs</a>
          <button className="btn-secondary" onClick={logout}>Sign out</button>
        </header>
        <main className="p-6"><Outlet /></main>
      </div>
    </div>
  );
}
