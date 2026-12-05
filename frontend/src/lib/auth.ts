export function getApiUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined" && window.location.hostname) {
    const host = window.location.hostname;
    if (host === "localhost" || host === "127.0.0.1") {
      return `http://${host}:8000`;
    }
    throw new Error("NEXT_PUBLIC_API_URL is not configured for production.");
  }
  if (process.env.NODE_ENV === "production") {
    throw new Error("NEXT_PUBLIC_API_URL is not configured for production.");
  }
  return "http://127.0.0.1:8000";
}

export type AuthUser = {
  id: string;
  email: string;
  full_name: string | null;
  is_active: boolean;
  is_verified: boolean;
  created_at: string;
};

let cachedCsrfToken: string | null = null;
let refreshPromise: Promise<boolean> | null = null;

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = document.cookie.match(new RegExp(`(?:^|; )${escaped}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

export function getCsrfToken(): string | null {
  return readCookie("agentdesk_csrf") || cachedCsrfToken;
}

function captureCsrfHeader(response: Response): void {
  const headerToken = response.headers.get("X-CSRF-Token");
  if (headerToken) {
    cachedCsrfToken = headerToken;
  }
}

export async function ensureCsrfToken(): Promise<string | null> {
  const existing = getCsrfToken();
  if (existing) return existing;

  try {
    const response = await fetch(`${getApiUrl()}/auth/csrf`, {
      method: "GET",
      credentials: "include",
    });
    captureCsrfHeader(response);
    return getCsrfToken();
  } catch {
    return null;
  }
}

export async function refreshSession(): Promise<boolean> {
  if (refreshPromise) {
    return refreshPromise;
  }

  refreshPromise = (async () => {
    try {
      const csrf = await ensureCsrfToken();
      const headers: Record<string, string> = {};
      if (csrf) {
        headers["X-CSRF-Token"] = csrf;
      }

      const response = await fetch(`${getApiUrl()}/auth/refresh`, {
        method: "POST",
        credentials: "include",
        headers,
      });
      captureCsrfHeader(response);
      return response.ok;
    } catch {
      return false;
    } finally {
      refreshPromise = null;
    }
  })();

  return refreshPromise;
}

export async function apiFetch(
  path: string,
  init: RequestInit = {},
  retryOn401 = true
): Promise<Response> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers);

  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfToken() || (await ensureCsrfToken());
    if (csrf && !headers.has("X-CSRF-Token")) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const response = await fetch(`${getApiUrl()}${path}`, {
    ...init,
    headers,
    credentials: "include",
  });
  captureCsrfHeader(response);

  if (
    response.status === 401 &&
    retryOn401 &&
    !path.startsWith("/auth/login") &&
    !path.startsWith("/auth/refresh") &&
    !path.startsWith("/auth/signup")
  ) {
    const refreshed = await refreshSession();
    if (refreshed) {
      return apiFetch(path, init, false);
    }
  }

  return response;
}

export async function getCurrentUser(): Promise<AuthUser | null> {
  try {
    const response = await apiFetch("/auth/me", { method: "GET" }, true);
    if (!response.ok) return null;
    return (await response.json()) as AuthUser;
  } catch {
    return null;
  }
}

export async function loginUser(
  email: string,
  password: string
): Promise<AuthUser> {
  const response = await apiFetch(
    "/auth/login",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    },
    false
  );

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data?.detail || "Invalid email or password.");
  }
  return data.user as AuthUser;
}

export async function signupUser(
  email: string,
  password: string,
  fullName?: string
): Promise<AuthUser> {
  const response = await apiFetch(
    "/auth/signup",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email,
        password,
        full_name: fullName?.trim() || null,
      }),
    },
    false
  );

  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data?.detail || "Could not create account.");
  }
  return data as AuthUser;
}

export async function logoutUser(): Promise<void> {
  try {
    await apiFetch("/auth/logout", { method: "POST" }, false);
  } finally {
    cachedCsrfToken = null;
  }
}

export async function requestPasswordReset(email: string): Promise<string> {
  const response = await apiFetch(
    "/auth/password-reset/request",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    },
    false
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data?.detail || "Could not process password reset request.");
  }
  return data?.message || "Password reset instructions sent if the account exists.";
}

export async function confirmPasswordReset(
  token: string,
  newPassword: string
): Promise<string> {
  const response = await apiFetch(
    "/auth/password-reset/confirm",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, new_password: newPassword }),
    },
    false
  );
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data?.detail || "Could not reset password.");
  }
  return data?.message || "Password has been reset.";
}
