"use client";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import BedrockConnections from "./bedrock-connections";
import ModelCatalog from "./model-catalog";

type Gateway = { id: string; name: string; status: string; inference_url: string };
type Key = { id: string; name: string; prefix: string; scopes: string[]; status: string;
  expires_at: string | null; last_used_at: string | null; retire_at: string | null };
type Issued = { key: Key; secret: string };
type Props = { organizationId: string; csrfToken: string; role: string; onBusyChange: (busy: boolean) => void };
const apiUrl = process.env.NEXT_PUBLIC_CONTROL_API_URL || "http://localhost:8001";

export default function GatewayKeys({ organizationId, csrfToken, role, onBusyChange }: Props) {
  const [gateways, setGateways] = useState<Gateway[]>([]);
  const [selected, setSelected] = useState("");
  const [loaded, setLoaded] = useState<{ id: string; rows: Key[] } | null>(null);
  const [issued, setIssued] = useState<Issued | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [secretNotice, setSecretNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [overlap, setOverlap] = useState("0");
  const dialog = useRef<HTMLDialogElement>(null);
  const id = selected || gateways[0]?.id || "";
  const gateway = gateways.find((row) => row.id === id);
  const keys = loaded?.id === id ? loaded.rows : [];
  const manage = role === "owner" || role === "admin";

  const request = useCallback(async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
    let response: Response;
    try {
      response = await fetch(apiUrl + path, { ...options, credentials: "include", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Organization-ID": organizationId,
          "X-CSRF-Token": csrfToken, ...options.headers } });
    } catch { throw new Error("Cannot reach the control API."); }
    const text = await response.text();
    let data;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail :
      Array.isArray(data?.detail) ? data.detail.map((row: { msg: string }) => row.msg).join("; ") :
        "Request failed (" + response.status + ").");
    return data as T;
  }, [organizationId, csrfToken]);

  useEffect(() => {
    let active = true;
    void request<{ items: Gateway[] }>("/api/gateways?include_archived=true")
      .then((data) => { if (active) setGateways(data.items); })
      .catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [request]);

  useEffect(() => {
    if (!id) return;
    let active = true;
    void request<Key[]>("/api/gateways/" + id + "/keys")
      .then((rows) => { if (active) setLoaded({ id, rows }); })
      .catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [id, request]);

  useEffect(() => { if (issued) dialog.current?.showModal(); }, [issued]);

  async function refreshKeys() {
    setLoaded({ id, rows: await request<Key[]>("/api/gateways/" + id + "/keys") });
  }

  async function perform(action: () => Promise<void>) {
    setBusy(true); onBusyChange(true); setError(""); setNotice("");
    try { await action(); }
    catch (failure) { setError(failure instanceof Error ? failure.message : "Request failed."); }
    finally { setBusy(false); onBusyChange(false); }
  }

  function reveal(value: Issued) { setSecretNotice(""); setIssued(value); }

  async function createGateway(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const name = new FormData(form).get("name");
    await perform(async () => {
      const row = await request<Gateway>("/api/gateways", { method: "POST", body: JSON.stringify({ name }) });
      setGateways((rows) => [row, ...rows]); setSelected(row.id); form.reset();
      setNotice("Gateway created.");
    });
  }

  async function createKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    await perform(async () => {
      const expiry = fields.get("expires_at") as string;
      reveal(await request<Issued>("/api/gateways/" + id + "/keys", {
        method: "POST", body: JSON.stringify({ name: fields.get("name"), scopes: fields.getAll("scopes"),
          expires_at: expiry ? new Date(expiry).toISOString() : null }),
      }));
      form.reset(); await refreshKeys();
    });
  }

  async function rotate(key: Key) {
    if (!window.confirm("Rotate " + key.name + "? Old key overlap: " + overlap + " seconds.")) return;
    await perform(async () => {
      reveal(await request<Issued>("/api/gateways/" + id + "/keys/" + key.id + "/rotate", {
        method: "POST", body: JSON.stringify({ overlap_seconds: Number(overlap) }),
      }));
      await refreshKeys();
    });
  }

  async function revoke(key: Key) {
    if (!window.confirm("Revoke " + key.name + "? Applications using it will lose access.")) return;
    await perform(async () => {
      await request("/api/gateways/" + id + "/keys/" + key.id, { method: "DELETE" });
      await refreshKeys(); setNotice("Key revoked.");
    });
  }

  function downloadSecret() {
    if (!issued || !window.confirm("Download a plaintext API secret? Store it securely and never commit it.")) return;
    const url = URL.createObjectURL(new Blob([issued.secret + "\n"], { type: "text/plain" }));
    const link = document.createElement("a");
    link.href = url; link.download = "byok-key-" + issued.key.id + ".txt"; link.click();
    URL.revokeObjectURL(url); setSecretNotice("Downloaded a plaintext secret. Move it to secure storage.");
  }

  return <section className="panel">
    <div className="section-heading"><h2>Gateway API keys</h2><span className="badge">F04</span></div>
    <p className="muted">Create a gateway and manage its keys. Secrets are shown once.</p>
    {error && <p className="message error" role="alert">{error}</p>}
    {notice && <p className="message success" role="status">{notice}</p>}
    <form onSubmit={createGateway}><fieldset disabled={busy || !manage}>
      <label>New gateway name<input name="name" required maxLength={100} /></label>
      <button type="submit">Create gateway</button>
    </fieldset></form>
    <label>Gateway<select value={id} disabled={busy || !gateways.length} onChange={(event) => {
      setSelected(event.target.value); setError(""); setNotice(""); setIssued(null);
    }}>
      {!gateways.length && <option value="">No gateways</option>}
      {gateways.map((row) => <option key={row.id} value={row.id}>{row.name} · {row.status}</option>)}
    </select></label>
    {gateway && <>
      <p className="hint mono">{gateway.inference_url}</p>
      <form onSubmit={createKey}><fieldset disabled={busy || !manage || gateway.status === "archived"}>
        <label>Key name<input name="name" required maxLength={100} /></label>
        <div className="scope-options">
          <label><input type="checkbox" name="scopes" value="inference:read" defaultChecked />Inference read</label>
          <label><input type="checkbox" name="scopes" value="models:read" defaultChecked />Models read</label>
        </div>
        <label>Expires at (optional, local time)<input name="expires_at" type="datetime-local" /></label>
        <button className="primary" type="submit">Issue API key</button>
      </fieldset></form>
      <label>Rotation overlap (seconds, 0–3600)<input type="number" min={0} max={3600} value={overlap}
        disabled={!manage || busy} onChange={(event) => setOverlap(event.target.value)} /></label>
      <button disabled={busy} onClick={() => perform(refreshKeys)}>Refresh keys</button>
      <div className="table-wrap"><table><thead><tr><th>Key</th><th>Status / expiry</th><th>Actions</th></tr></thead><tbody>
        {keys.map((key) => <tr key={key.id}><td><strong>{key.name}</strong><span className="member-email mono">{key.prefix}…</span>
          <span className="member-email">{key.scopes.join(", ")}</span>
          <span className="member-email">Last used: {key.last_used_at ? new Date(key.last_used_at).toLocaleString() : "Never"}</span></td>
          <td><span className="badge">{key.status}</span><span className="member-email">{key.expires_at ? new Date(key.expires_at).toLocaleString() : "No expiry"}</span>
            {key.retire_at && <span className="member-email">Retires: {new Date(key.retire_at).toLocaleString()}</span>}</td>
          <td><div className="key-actions"><button disabled={busy || !manage || gateway.status === "archived" || key.status !== "active"} onClick={() => rotate(key)}>Rotate</button>
            <button className="danger-text" disabled={busy || !manage || key.status === "revoked"} onClick={() => revoke(key)}>Revoke</button></div></td></tr>)}
      </tbody></table></div>
      {!keys.length && <p className="hint">{loaded?.id === id ? "No keys issued." : "Loading keys…"}</p>}
      <p className="hint">Showing up to 100 gateways and keys.</p>
      <BedrockConnections key={id} gatewayId={id} organizationId={organizationId} csrfToken={csrfToken} role={role} gatewayStatus={gateway.status} onBusyChange={(value) => { setBusy(value); onBusyChange(value); }} />
      <ModelCatalog key={"models-" + id} gatewayId={id} organizationId={organizationId} csrfToken={csrfToken} role={role} gatewayStatus={gateway.status} onBusyChange={(value) => { setBusy(value); onBusyChange(value); }} />
    </>}
    <dialog ref={dialog} className="key-modal" onClose={() => setIssued(null)}>
      {issued && <><h2>Save your API key now</h2><p>This is the only time the full secret is displayed. It cannot be retrieved later.</p>
        <label>API secret<textarea readOnly value={issued.secret} rows={3} /></label>
        <p className="hint">Use a secret manager. Downloads contain plaintext credentials.</p>
        <div className="actions"><button onClick={async () => {
          try { await navigator.clipboard.writeText(issued.secret); setSecretNotice("Copied to clipboard."); }
          catch { setSecretNotice("Clipboard unavailable. Select and copy the secret manually."); }
        }}>Copy secret</button><button onClick={downloadSecret}>Download secret</button></div>
        {secretNotice && <p role="status">{secretNotice}</p>}
        <button className="primary" onClick={() => dialog.current?.close()}>I saved it — close</button>
      </>}
    </dialog>
  </section>;
}
