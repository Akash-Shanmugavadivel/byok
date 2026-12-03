"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";

type Capabilities = { streaming: boolean; tools: boolean; vision: false; json: false; context_window: number | null };
type Deployment = { id: string; alias: string; provider_id: string; provider_model: string;
  capabilities: Capabilities; enabled: boolean; available: boolean; unavailable_reason: string | null };
type Provider = { id: string; name: string; status: string; config: { model_id: string } };
type Props = { organizationId: string; gatewayId: string; csrfToken: string; role: string;
  gatewayStatus: string; onBusyChange: (busy: boolean) => void };
const apiUrl = process.env.NEXT_PUBLIC_CONTROL_API_URL || "http://localhost:8001";

export default function ModelCatalog(props: Props) {
  const [rows, setRows] = useState<Deployment[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [editing, setEditing] = useState<Deployment | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const base = "/api/gateways/" + props.gatewayId;
  const mutable = ["owner", "admin"].includes(props.role) && props.gatewayStatus !== "archived";
  const request = useCallback(async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
    const response = await fetch(apiUrl + path, { ...options, credentials: "include", cache: "no-store",
      headers: { "Content-Type": "application/json", "X-Organization-ID": props.organizationId,
        "X-CSRF-Token": props.csrfToken } });
    const data = response.status === 204 ? null : await response.json();
    if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Request failed (" + response.status + ").");
    return data as T;
  }, [props.organizationId, props.csrfToken]);
  const load = useCallback(async () => {
    const [models, connections] = await Promise.all([
      request<Deployment[]>(base + "/models"), request<Provider[]>(base + "/providers"),
    ]);
    return { models, connections };
  }, [base, request]);
  useEffect(() => {
    let active = true;
    void load().then(({ models, connections }) => { if (active) { setRows(models); setProviders(connections); } })
      .catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [load]);
  async function perform(action: () => Promise<void>) {
    setBusy(true); props.onBusyChange(true); setError("");
    try {
      await action();
      const { models, connections } = await load(); setRows(models); setProviders(connections);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Request failed."); }
    finally { setBusy(false); props.onBusyChange(false); }
  }
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    await perform(async () => {
      await request(base + "/models" + (editing ? "/" + editing.id : ""), {
        method: editing ? "PATCH" : "POST", body: JSON.stringify({
          alias: fields.get("alias"), provider_id: fields.get("provider_id"), provider_model: fields.get("provider_model"),
          capabilities: { streaming: fields.has("streaming"), tools: fields.has("tools"), vision: false, json: false,
            context_window: fields.get("context_window") ? Number(fields.get("context_window")) : null },
        }),
      });
      setEditing(null); form.reset();
    });
  }
  return <section className="bedrock-section">
    <div className="section-heading"><h2>Model aliases</h2><span className="badge">F11</span></div>
    <p className="muted">Clients use an alias such as fast. Change its Bedrock deployment here without changing client configuration.</p>
    {error && <p className="message error" role="alert">{error}</p>}
    <button disabled={busy} onClick={() => void perform(async () => {})}>Refresh models and connections</button>
    {mutable && <form key={editing?.id || "new"} onSubmit={save}><fieldset disabled={busy || !providers.length}>
      <label>Alias<input name="alias" defaultValue={editing?.alias} pattern="[a-z][a-z0-9]*([-_][a-z0-9]+)*" maxLength={64} placeholder="fast" required /></label>
      <label>AWS connection<select name="provider_id" defaultValue={editing?.provider_id || providers[0]?.id} required>
        {providers.map((provider) => <option key={provider.id} value={provider.id}>{provider.name} · {provider.status}</option>)}
      </select></label>
      <label>Bedrock model or inference-profile ID<input name="provider_model" defaultValue={editing?.provider_model}
        maxLength={2048} required placeholder="Model ID from your AWS account" /></label>
      <label className="inline-check"><input name="streaming" type="checkbox" defaultChecked={editing?.capabilities.streaming} />Supports streaming</label>
      <label className="inline-check"><input name="tools" type="checkbox" defaultChecked={editing?.capabilities.tools} />Supports tools</label>
      <label>Context window (tokens, optional)<input name="context_window" type="number" min={1} max={10000000}
        defaultValue={editing?.capabilities.context_window ?? ""} /></label>
      <p className="hint">Capabilities are your declarations; verify them for the chosen AWS model. Vision and JSON mode are unavailable in the current adapter. A healthy connection is required for public visibility.</p>
      <button className="primary" type="submit">{editing ? "Save alias" : "Register alias"}</button>
      {editing && <button type="button" onClick={() => setEditing(null)}>Cancel edit</button>}
    </fieldset></form>}
    {!providers.length && <p className="hint">Add a Bedrock connection, then refresh this catalog.</p>}
    {rows.map((row) => <article className="provider-card" key={row.id}>
      <div className="section-heading"><strong>{row.alias}</strong><span className="badge">{row.available ? "available" : row.unavailable_reason}</span></div>
      <p className="hint mono">{row.provider_model}</p>
      <p className="hint">Connection: {providers.find((provider) => provider.id === row.provider_id)?.name || row.provider_id}</p>
      <p className="hint">Streaming: {row.capabilities.streaming ? "yes" : "no"} · Tools: {row.capabilities.tools ? "yes" : "no"} · Context: {row.capabilities.context_window ?? "unknown"}</p>
      <div className="key-actions">
        <button disabled={busy || !mutable} onClick={() => setEditing(row)}>Edit</button>
        <button disabled={busy || !mutable} onClick={() => void perform(async () => {
          await request(base + "/models/" + row.id, { method: "PATCH", body: JSON.stringify({ enabled: !row.enabled }) });
        })}>{row.enabled ? "Disable" : "Enable"}</button>
        <button className="danger-text" disabled={busy || !mutable} onClick={() => {
          if (window.confirm("Delete alias " + row.alias + "? Clients using it will lose access.")) void perform(async () => {
            await request(base + "/models/" + row.id, { method: "DELETE" });
            if (editing?.id === row.id) setEditing(null);
          });
        }}>Delete alias</button>
      </div>
    </article>)}
    {!rows.length && <p className="hint">No aliases registered.</p>}
    <p className="hint">Showing up to 100 models and connections. Refresh after changing a connection.</p>
  </section>;
}
