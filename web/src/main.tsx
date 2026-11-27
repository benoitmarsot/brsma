import Keycloak from "keycloak-js";
import { useEffect, useState } from "react";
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

function App() {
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

  if (status === "signed-in") {
    const scope = keycloak?.tokenParsed?.scope;
    const scopes = new Set(typeof scope === "string" ? scope.split(/\s+/) : []);
    const username = [
      keycloak?.idTokenParsed?.preferred_username,
      keycloak?.tokenParsed?.preferred_username,
    ].find((claim: unknown): claim is string => typeof claim === "string" && claim.trim() !== "");

    return (
      <main className="workspace">
        <div className="workspace-content">
          <header className="workspace-header">
            <div>
              <p className="eyebrow">Portfolio management</p>
              <h1>BRSMA Workspace</h1>
              <p className="muted">Manage accounts and models, review drift, and preview rebalances.</p>
            </div>
            <div className="workspace-session">
              <a className="assistant-jump" href="#assistant-panel">Go to assistant</a>
              <span className="muted wrap">
                {username ? <>Signed in as <strong>{username}</strong></> : "Signed in (username unavailable)"}
              </span>
              <button type="button" className="secondary" disabled={pending} onClick={() => redirectToKeycloak("logout")}>
                {pending ? "Signing out..." : "Sign out"}
              </button>
            </div>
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
    );
  }

  return (
    <main className="sign-in">
      <h1>BRSMA</h1>
      {status === "loading" && <p role="status">Preparing sign-in...</p>}
      {error && <p role="alert">{error}</p>}
      {status === "signed-out" && (
        <>
          <p>Sign in to your BRSMA account.</p>
          <button type="button" disabled={pending} onClick={() => redirectToKeycloak("login")}>
            {pending ? "Opening Keycloak..." : "Sign in with Keycloak"}
          </button>
        </>
      )}
    </main>
  );
}

const root = document.getElementById("root");
if (!root) {
  throw new Error("Missing React root element");
}

createRoot(root).render(<App />);
