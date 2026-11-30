import { StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth";
import Layout from "./components/Layout";
import "./index.css";
import Accounts from "./pages/Accounts";
import Admin from "./pages/Admin";
import Analytics from "./pages/Analytics";
import Complaints from "./pages/Complaints";
import ContentDetail from "./pages/ContentDetail";
import ContentList from "./pages/ContentList";
import Creators from "./pages/Creators";
import Discovery from "./pages/Discovery";
import Licences from "./pages/Licences";
import Login from "./pages/Login";
import Media from "./pages/Media";
import Overview from "./pages/Overview";
import Publishing from "./pages/Publishing";
import RightsChecks from "./pages/RightsChecks";
import Sources from "./pages/Sources";

function Gate({ children }: { children: ReactNode }) {
  const { me, loading } = useAuth();
  if (loading) return <div className="p-10 text-slate-500">Loading…</div>;
  if (!me) return <Login />;
  return <>{children}</>;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AuthProvider>
      <HashRouter>
        <Gate>
          <Routes>
            <Route element={<Layout />}>
              <Route index element={<Overview />} />
              <Route path="discovery" element={<Discovery />} />
              <Route path="creators" element={<Creators />} />
              <Route path="sources" element={<Sources />} />
              <Route path="licences" element={<Licences />} />
              <Route path="rights" element={<RightsChecks />} />
              <Route path="complaints" element={<Complaints />} />
              <Route path="content" element={<ContentList />} />
              <Route path="content/:id" element={<ContentDetail />} />
              <Route path="media" element={<Media />} />
              <Route path="publishing" element={<Publishing />} />
              <Route path="accounts" element={<Accounts />} />
              <Route path="analytics" element={<Analytics />} />
              <Route path="admin" element={<Admin />} />
              <Route path="*" element={<div>Page not found.</div>} />
            </Route>
          </Routes>
        </Gate>
      </HashRouter>
    </AuthProvider>
  </StrictMode>,
);
