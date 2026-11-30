// Small fetch wrapper: bearer token, one silent refresh on 401, structured errors.

export type Page<T> = { items: T[]; total: number; limit: number; offset: number };

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const KEY = "ccipa.tokens";
type Tokens = { access_token: string; refresh_token: string };

export function getTokens(): Tokens | null {
  const raw = sessionStorage.getItem(KEY);
  return raw ? (JSON.parse(raw) as Tokens) : null;
}
export function setTokens(t: Tokens | null) {
  if (t) sessionStorage.setItem(KEY, JSON.stringify(t));
  else sessionStorage.removeItem(KEY);
}

let onLogout: () => void = () => {};
export function setLogoutHandler(fn: () => void) {
  onLogout = fn;
}

async function refresh(): Promise<boolean> {
  const t = getTokens();
  if (!t) return false;
  const r = await fetch("/api/v1/auth/refresh", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: t.refresh_token }),
  });
  if (!r.ok) return false;
  setTokens(await r.json());
  return true;
}

async function toError(r: Response): Promise<ApiError> {
  try {
    const body = await r.json();
    const e = body.error ?? {};
    let msg: string = e.message ?? r.statusText;
    if (Array.isArray(e.details) && e.details.length) {
      msg += ": " + e.details.map((d: { loc?: string[]; msg?: string }) =>
        `${(d.loc ?? []).slice(1).join(".")} ${d.msg ?? ""}`).join("; ");
    }
    return new ApiError(r.status, e.code ?? "error", msg);
  } catch {
    return new ApiError(r.status, "error", r.statusText);
  }
}

export async function raw(path: string, init: RequestInit = {}, retry = true): Promise<Response> {
  const t = getTokens();
  const headers = new Headers(init.headers);
  if (t) headers.set("Authorization", `Bearer ${t.access_token}`);
  const r = await fetch(`/api/v1${path}`, { ...init, headers });
  if (r.status === 401 && retry && t) {
    if (await refresh()) return raw(path, init, false);
    setTokens(null);
    onLogout();
  }
  if (!r.ok) throw await toError(r);
  return r;
}

export async function api<T = unknown>(path: string, method = "GET", body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "Content-Type": "application/json" };
  }
  const r = await raw(path, init);
  if (r.status === 204) return undefined as T;
  const type = r.headers.get("content-type") ?? "";
  return (type.includes("json") ? r.json() : r.text()) as Promise<T>;
}

export async function login(email: string, password: string): Promise<void> {
  const form = new URLSearchParams({ username: email, password });
  const r = await fetch("/api/v1/auth/login", { method: "POST", body: form });
  if (!r.ok) throw await toError(r);
  setTokens(await r.json());
}

export async function blobUrl(path: string): Promise<string> {
  const r = await raw(path);
  return URL.createObjectURL(await r.blob());
}

export async function download(path: string, filename: string) {
  const url = await blobUrl(path);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
