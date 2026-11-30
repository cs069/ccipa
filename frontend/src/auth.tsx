import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api, getTokens, login as apiLogin, setLogoutHandler, setTokens } from "./api";

export type Role = "admin" | "rights_manager" | "editor" | "viewer";
export type Me = { id: number; email: string; full_name: string; role: Role };

type Ctx = {
  me: Me | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  can: (...roles: Role[]) => boolean;
};

const AuthContext = createContext<Ctx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    if (!getTokens()) {
      setMe(null);
      setLoading(false);
      return;
    }
    try {
      setMe(await api<Me>("/auth/me"));
    } catch {
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    setLogoutHandler(() => setMe(null));
    load();
  }, [load]);

  const value: Ctx = {
    me,
    loading,
    login: async (email, password) => {
      await apiLogin(email, password);
      await load();
    },
    logout: async () => {
      try {
        await api("/auth/logout", "POST");
      } catch {
        /* token may already be invalid */
      }
      setTokens(null);
      setMe(null);
    },
    can: (...roles) => !!me && (me.role === "admin" || roles.includes(me.role)),
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): Ctx {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth outside AuthProvider");
  return ctx;
}
