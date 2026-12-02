// Who is logged in. The session (token, username, role) is kept in sessionStorage: it survives a page
// reload but not closing the tab. The role decides which parts of the UI are shown; the API checks it
// again on every request, so hiding a button is only for convenience, never the security.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { login as apiLogin, request, setUnauthorizedHandler, type Session } from "./api";

const KEY = "recipeai.session";

interface AuthValue {
  session: Session | null;
  isAdmin: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
  get: <T>(path: string) => Promise<T>;
  post: <T>(path: string, body?: unknown) => Promise<T>;
}

const AuthContext = createContext<AuthValue | null>(null);

function load(): Session | null {
  try {
    const raw = sessionStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(load);

  const logout = useCallback(() => {
    sessionStorage.removeItem(KEY);
    setSession(null);
  }, []);

  useEffect(() => setUnauthorizedHandler(logout), [logout]);

  const value = useMemo<AuthValue>(() => {
    const need = () => {
      if (!session) throw new Error("not logged in");
      return session;
    };
    return {
      session,
      isAdmin: session?.role === "admin",
      login: async (username, password) => {
        const s = await apiLogin(username, password);
        sessionStorage.setItem(KEY, JSON.stringify(s));
        setSession(s);
      },
      logout,
      get: (path) => request(need(), path),
      post: (path, body) =>
        request(need(), path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
    };
  }, [session, logout]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth outside AuthProvider");
  return value;
}
