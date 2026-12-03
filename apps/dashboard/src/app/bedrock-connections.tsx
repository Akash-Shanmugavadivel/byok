"use client";
import { useCallback, useEffect, useState, type FormEvent } from "react";

type Config = { region: string; model_id: string; timeout_ms: number;
  guardrail: { identifier: string; version: string } | null };
type Connection = { id: string; name: string; config: Config; auth_mode: string; status: string;
  updated_at: string; last_tested_at: string | null; last_error_code: string | null };
type Props = { organizationId: string; gatewayId: string; csrfToken: string; role: string;
  gatewayStatus: string; onBusyChange: (busy: boolean) => void };
type Fields = Record<string, unknown>;
const apiUrl = process.env.NEXT_PUBLIC_CONTROL_API_URL || "http://localhost:8001";

function BedrockForm({ initial, disabled, onSave }: {
  initial?: Connection; disabled: boolean; onSave: (payload: Fields) => Promise<void>;
}) {
  const [mode, setMode] = useState(initial?.auth_mode || "static");
  const [replace, setReplace] = useState(!initial);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const value = (name: string) => String(fields.get(name) || "");
    const config = { region: value("region"), model_id: value("model_id"),
      timeout_ms: Number(value("timeout_ms")), guardrail: value("guardrail_id") ?
        { identifier: value("guardrail_id"), version: value("guardrail_version") } : null };
    const credentials = mode === "static" ? { mode, access_key_id: value("access_key_id"),
      secret_access_key: value("secret_access_key"), ...(value("session_token") ? { session_token: value("session_token") } : {}) } :
      mode === "assume_role" ? { mode, role_arn: value("role_arn"),
        ...(value("external_id") ? { external_id: value("external_id") } : {}) } : { mode };
    const payload: Fields = { name: value("name"), config };
    if (replace) payload.credentials = credentials;
    await onSave(payload);
    // Clear entered credentials after a successful save; read APIs never repopulate them.
    form.reset();
  }
  return <form onSubmit={(event) => { void submit(event).catch(() => {}); }}>
    <fieldset disabled={disabled}>
      <label>Connection name<input name="name" defaultValue={initial?.name} required maxLength={100} /></label>
      <label>AWS region<input name="region" defaultValue={initial?.config.region || "us-east-1"} required /></label>
      <label>Bedrock model or inference-profile ID<input name="model_id" defaultValue={initial?.config.model_id}
        placeholder="Model ID from your AWS account" required maxLength={2048} /></label>
      <label>Timeout (milliseconds)<input name="timeout_ms" type="number" min={1000} max={120000}
        defaultValue={initial?.config.timeout_ms || 30000} required /></label>
      <label>Guardrail identifier (optional)<input name="guardrail_id" defaultValue={initial?.config.guardrail?.identifier || ""} /></label>
      <label>Guardrail version<input name="guardrail_version" defaultValue={initial?.config.guardrail?.version || "DRAFT"} /></label>
      {initial && <label className="inline-check"><input type="checkbox" checked={replace} onChange={(event) => setReplace(event.target.checked)} />Replace stored credentials</label>}
      {replace && <>
        <label>Credential mode<select value={mode} onChange={(event) => setMode(event.target.value)}>
          <option value="static">Supplied AWS credentials</option><option value="default_chain">Server credential chain</option>
          <option value="assume_role">Assume an IAM role</option>
        </select></label>
        {mode === "static" && <>
          <label>AWS access key ID<input name="access_key_id" type="password" autoComplete="off" required minLength={16} maxLength={128} /></label>
          <label>AWS secret access key<input name="secret_access_key" type="password" autoComplete="new-password" required minLength={16} maxLength={256} /></label>
          <label>AWS session token (optional)<input name="session_token" type="password" autoComplete="off" maxLength={16000} /></label>
        </>}
        {mode === "assume_role" && <>
          <label>Role ARN<input name="role_arn" required placeholder="arn:aws:iam::123456789012:role/Bedrock" /></label>
          <label>External ID (optional)<input name="external_id" type="password" autoComplete="off" /></label>
        </>}
        {mode !== "static" && <p className="hint">The operator must approve this mode/role for your organization. Server credentials are never sent to your browser.</p>}
      </>}
      <p className="hint">Credentials are encrypted by the server. Configure BYOK_PROVIDER_MASTER_KEY before saving. Editing settings does not reveal existing secrets.</p>
      <button className="primary" type="submit">{initial ? "Save AWS connection" : "Add AWS connection"}</button>
    </fieldset>
  </form>;
}

export default function BedrockConnections(props: Props) {
  const [rows, setRows] = useState<Connection[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const base = "/api/gateways/" + props.gatewayId + "/providers";
  const manage = props.role === "owner" || props.role === "admin";
  const mutable = manage && props.gatewayStatus !== "archived";
  const request = useCallback(async <T,>(path: string, options: RequestInit = {}): Promise<T> => {
    let response: Response;
    try {
      response = await fetch(apiUrl + path, { ...options, credentials: "include", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Organization-ID": props.organizationId,
          "X-CSRF-Token": props.csrfToken, ...options.headers } });
    } catch { throw new Error("Cannot reach the control API."); }
    const text = await response.text();
    let data;
    try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
    if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail :
      Array.isArray(data?.detail) ? data.detail.map((entry: { msg: string }) => entry.msg).join("; ") : "Request failed.");
    return data as T;
  }, [props.organizationId, props.csrfToken]);

  useEffect(() => {
    let active = true;
    void request<Connection[]>(base).then((result) => { if (active) setRows(result); })
      .catch((failure: Error) => { if (active) setError(failure.message); });
    return () => { active = false; };
  }, [base, request]);

  async function perform(action: () => Promise<void>) {
    setBusy(true); props.onBusyChange(true); setError(""); setNotice("");
    try { await action(); }
    catch (failure) {
      setError(failure instanceof Error ? failure.message : "Request failed.");
      throw failure;
    } finally { setBusy(false); props.onBusyChange(false); }
  }

  const refresh = async () => setRows(await request<Connection[]>(base));
  const quietly = (action: () => Promise<void>) => { void perform(action).catch(() => {}); };

  return <section className="bedrock-section">
    <div className="section-heading"><h2>AWS Bedrock connections</h2><span className="badge">F05 / F09</span></div>
    <p className="muted">Only AWS Bedrock is available in this release. Saving a connection makes no AWS call.</p>
    {error && <p className="message error" role="alert">{error}</p>}
    {notice && <p className="message success" role="status">{notice}</p>}
    {mutable && <details><summary>Add AWS Bedrock connection</summary>
      <BedrockForm disabled={busy} onSave={async (payload) => perform(async () => {
        await request(base, { method: "POST", body: JSON.stringify(payload) });
        await refresh(); setNotice("AWS connection saved. Test it explicitly when ready.");
      })} />
    </details>}
    <button disabled={busy} onClick={() => quietly(refresh)}>Refresh AWS connections</button>
    {!rows.length && <p className="hint">No AWS connections configured.</p>}
    {rows.map((connection) => <article className="provider-card" key={connection.id}>
      <div className="section-heading"><strong>{connection.name}</strong><span className="badge">{connection.status}</span></div>
      <p className="hint mono">{connection.config.region} · {connection.config.model_id}</p>
      <p className="hint">Credentials: configured · {connection.auth_mode}. Secrets are never returned.</p>
      <p className="hint">Last test: {connection.last_tested_at ? new Date(connection.last_tested_at).toLocaleString() : "Never"}{connection.last_error_code ? " · " + connection.last_error_code : ""}</p>
      <div className="key-actions">
        <button disabled={busy || !mutable || connection.status === "disabled"} onClick={() => {
          if (!window.confirm("Test AWS Bedrock? This sends a small billable model request using this connection.")) return;
          quietly(async () => {
            const result = await request<{ success: boolean; message: string; code: string }>(base + "/" + connection.id + "/test", { method: "POST" });
            await refresh();
            if (result.success) setNotice(result.message);
            else setError(result.message + " (" + result.code + ")");
          });
        }}>Test connection (paid request)</button>
        <button disabled={busy || !mutable} onClick={() => setEditing(editing === connection.id ? null : connection.id)}>Edit</button>
        <button disabled={busy || !mutable} onClick={() => quietly(async () => {
          await request(base + "/" + connection.id, { method: "PATCH", body: JSON.stringify({ enabled: connection.status === "disabled" }) });
          await refresh();
        })}>{connection.status === "disabled" ? "Enable" : "Disable"}</button>
        <button className="danger-text" disabled={busy || !manage} onClick={() => {
          if (!window.confirm("Delete " + connection.name + ", its stored AWS credentials, and all its model aliases? This cannot be undone.")) return;
          quietly(async () => { await request(base + "/" + connection.id, { method: "DELETE" }); await refresh(); });
        }}>Delete</button>
      </div>
      {editing === connection.id && <BedrockForm key={connection.id + connection.updated_at} initial={connection} disabled={busy || !mutable} onSave={async (payload) => perform(async () => {
        await request(base + "/" + connection.id, { method: "PATCH", body: JSON.stringify(payload) });
        await refresh(); setEditing(null); setNotice("AWS connection updated; test status reset when configuration changes.");
      })} />}
    </article>)}
    <p className="hint">IAM: permit bedrock:InvokeModel and bedrock:InvokeModelWithResponseStream for the selected model/profile. Guardrails additionally require bedrock:ApplyGuardrail. AssumeRole needs operator allowlisting and an IAM trust policy. See docs/features/F05-AWS.md.</p>
  </section>;
}
