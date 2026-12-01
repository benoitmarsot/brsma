// Author: benoitmarsot

import Keycloak from "keycloak-js";
import { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { createRoot } from "react-dom/client";
import { createApi } from "./api";
import { Assistant } from "./assistant";
import { PaneDivider } from "./pane-divider";
import { PhaseOne } from "./phase-one";
import "./style.css";

const keycloakUrl: string =
  import.meta.env.VITE_KEYCLOAK_URL ??
  (import.meta.env.DEV ? "https://localhost:8443" : "");
const keycloak = keycloakUrl
  ? new Keycloak({ url: keycloakUrl, realm: "brsma", clientId: "brsma-web" })
  : null;
const redirectUri = new URL("/", window.location.origin).href;
const api = createApi(async () => {
  if (!keycloak?.authenticated) throw new Error("Sign in to access the BRSMA API.");
  await keycloak.updateToken(30);
  if (!keycloak.token) throw new Error("Your session expired. Sign in again.");
  return keycloak.token;
});
const minAssistantWidth = 40;
const maxAssistantWidth = 75;
const themeKey = "brsma-theme";
const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
type Theme = "light" | "dark";

function savedTheme(): Theme | null {
  try {
    const stored = window.localStorage.getItem(themeKey);
    if (stored === "light" || stored === "dark") return stored;
  } catch (error) {
    console.warn("Could not read the BRSMA theme preference.", error);
  }
  return null;
}

function subscribeToSystemTheme(notify: () => void) {
  systemTheme.addEventListener("change", notify);
  return () => systemTheme.removeEventListener("change", notify);
}

function getSystemTheme(): Theme {
  return systemTheme.matches ? "dark" : "light";
}

function useTheme() {
  const [preference, setPreference] = useState(savedTheme);
  const system = useSyncExternalStore(subscribeToSystemTheme, getSystemTheme);
  const theme = preference ?? system;

  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  function setTheme(next: Theme) {
    setPreference(next);
    try {
      window.localStorage.setItem(themeKey, next);
    } catch (error) {
      console.warn("Could not save the BRSMA theme preference.", error);
    }
  }

  return { theme, setTheme };
}

function ThemeToggle({ theme, setTheme }: ReturnType<typeof useTheme>) {
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button type="button" className="secondary theme-toggle" onClick={() => setTheme(next)}>
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {next === "dark" ? <path d="M21 13a9 9 0 0 1-10-10 9 9 0 1 0 10 10Z" />
          : <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42" /></>}
      </svg>
      {next === "dark" ? "Dark mode" : "Light mode"}
    </button>
  );
}

function AccountMenu({ username, theme, setTheme, signingOut, onSignOut }: ReturnType<typeof useTheme> & {
  username: string;
  signingOut: boolean;
  onSignOut: () => void;
}) {
  const details = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    function dismissOutside(event: PointerEvent) {
      const menu = details.current;
      if (menu?.open && event.target instanceof Node && !menu.contains(event.target)) menu.open = false;
    }

    document.addEventListener("pointerdown", dismissOutside);
    return () => document.removeEventListener("pointerdown", dismissOutside);
  }, []);

  return (
    <details className="account-menu" ref={details}
      onKeyDown={(event) => {
        const menu = event.currentTarget;
        if (event.key !== "Escape" || !menu.open) return;
        event.preventDefault();
        menu.open = false;
        menu.querySelector("summary")?.focus();
      }}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
      }}>
      <summary className="secondary" title={username}>{username}</summary>
      <div className="account-menu-panel">
        <ThemeToggle theme={theme} setTheme={setTheme} />
        <button type="button" className="secondary" disabled={signingOut} onClick={onSignOut}>
          {signingOut ? "Signing out..." : "Sign out"}
        </button>
      </div>
    </details>
  );
}

function App() {
  const appearance = useTheme();
  const [status, setStatus] = useState<"loading" | "signed-out" | "signed-in" | "error">(
    "loading",
  );
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [accountId, setAccountId] = useState<string | null>(null);
  const [sourceAccount, setSourceAccount] = useState<{ id: string } | null>(null);
  const [sourceProposal, setSourceProposal] = useState<{ id: string } | null>(null);
  const [assistantWidth, setAssistantWidth] = useState(50);

  useEffect(() => {
    if (!keycloak) {
      setError("Sign-in is not configured. Set VITE_KEYCLOAK_URL and rebuild the web UI.");
      setStatus("error");
      return;
    }

    keycloak.onTokenExpired = async () => {
      try {
        await keycloak.updateToken(30);
      } catch {
        keycloak.clearToken();
        setStatus("signed-out");
        setError("Your session could not be renewed. Please sign in again.");
      }
    };

    keycloak
      .init({ redirectUri, pkceMethod: "S256", checkLoginIframe: false })
      .then((authenticated) => setStatus(authenticated ? "signed-in" : "signed-out"))
      .catch(() => {
        setError("Could not complete Keycloak sign-in. Reload the page to try again.");
        setStatus("error");
      });
  }, []);

  async function redirectToKeycloak(action: "login" | "logout") {
    if (!keycloak) return;
    setPending(true);
    setError("");
    try {
      await keycloak[action]({ redirectUri });
    } catch {
      setError(action === "login"
        ? "Could not start Keycloak sign-in. Please try again."
        : "Could not sign out. Please try again.");
      setPending(false);
    }
  }

  const signedIn = status === "signed-in";
  const scope = keycloak?.tokenParsed?.scope;
  const scopes = new Set(typeof scope === "string" ? scope.split(/\s+/) : []);
  const username = [
    keycloak?.idTokenParsed?.preferred_username,
    keycloak?.tokenParsed?.preferred_username,
  ].find((claim: unknown): claim is string => typeof claim === "string" && claim.trim() !== "");

  return (
    <div className={`app-shell${signedIn ? " is-workspace" : ""}`}>
      <header className="app-bar">
        <div className="app-brand">
          <svg className="brand-mark" width="36" height="36" viewBox="0 0 36 36" aria-hidden="true">
            <path d="M9 25l7-7 5 3 6-10m-5 0h5v5" fill="none" stroke="currentColor"
              strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>BRSMA</span>
        </div>
        {signedIn ? (
          <AccountMenu {...appearance} username={username ?? "Account"} signingOut={pending}
            onSignOut={() => redirectToKeycloak("logout")} />
        ) : <ThemeToggle {...appearance} />}
      </header>
      {signedIn ? (
        <main className="workspace">
          <div className="workspace-content">
            <header className="workspace-header">
              <p className="eyebrow">Portfolio management</p>
              <h1>Portfolio workspace</h1>
              <p>Manage accounts and models, review drift, and preview rebalances.</p>
              <a className="assistant-jump" href="#assistant-panel">Go to assistant</a>
            </header>
            {error && <p role="alert">{error}</p>}
            <PhaseOne api={api} sourceAccount={sourceAccount} sourceProposal={sourceProposal} onAccountChange={setAccountId}
              canWrite={scopes.has("accounts:write")} canReadLedger={scopes.has("ledger:read")}
              canWriteLedger={scopes.has("ledger:write")} scopes={scopes} />
          </div>
          <PaneDivider className="assistant-resize" label="Assistant width" controls="assistant-panel"
            reverse min={minAssistantWidth} max={maxAssistantWidth} value={assistantWidth} onResize={setAssistantWidth} />
          <div className="workspace-assistant" style={{ flexBasis: `${assistantWidth}%` }}>
            <Assistant api={api} accountId={accountId} onOpenAccount={(id) => setSourceAccount({ id })}
              onOpenProposal={(id) => setSourceProposal({ id })} />
          </div>
        </main>
      ) : (
        <main className="entry-layout">
          <section className="entry-hero">
            <div>
              <p className="eyebrow">Portfolio management</p>
              <h1>A clearer view of your portfolios.</h1>
              <p>Manage accounts, monitor drift, and preview rebalances in one workspace.</p>
            </div>
            <svg className="entry-chart" viewBox="0 0 400 150" fill="none" aria-hidden="true">
              <path className="chart-grid" d="M0 25h400M0 75h400M0 125h400M50 0v150M150 0v150M250 0v150M350 0v150" />
              <path className="chart-area" d="M0 125 50 106l50 6 50-39 50 15 50-40 50 11 50-39 50 4v126H0Z" />
              <path className="chart-line" d="M0 125 50 106l50 6 50-39 50 15 50-40 50 11 50-39 50 4" />
              <circle cx="350" cy="20" r="4" />
            </svg>
          </section>
          <section className="sign-in" aria-labelledby="sign-in-title">
            <p className="eyebrow">Workspace access</p>
            <h2 id="sign-in-title">Sign in to BRSMA</h2>
            {status === "loading" && <p role="status">Preparing sign-in...</p>}
            {error && <p role="alert">{error}</p>}
            {status === "signed-out" && (
              <>
                <p className="muted">Use your BRSMA account to open the portfolio workspace.</p>
                <button type="button" disabled={pending} onClick={() => redirectToKeycloak("login")}>
                  {pending ? "Opening Keycloak..." : "Sign in with Keycloak"}
                </button>
              </>
            )}
          </section>
        </main>
      )}
    </div>
  );
}

const root = document.getElementById("root");
if (!root) {
  throw new Error("Missing React root element");
}

createRoot(root).render(<App />);
