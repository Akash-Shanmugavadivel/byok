"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import GatewayKeys from "./gateway-keys";

type Role = "owner" | "admin" | "viewer";
type Identity = { user: { id: string; email: string; display_name: string }; csrf_token: string };
type Organization = { id: string; name: string; role: Role };
type Member = { user_id: string; email: string; display_name: string; role: Role };
const apiUrl = process.env.NEXT_PUBLIC_CONTROL_API_URL || "http://localhost:8001";

class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(apiUrl + path, { ...options, credentials: "include", cache: "no-store" });
  } catch { throw new Error("Cannot reach the control API at " + apiUrl + "."); }
  const text = await response.text();
  let data;
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  if (!response.ok) {
    throw new ApiError(typeof data?.detail === "string" ? data.detail :
      Array.isArray(data?.detail) ? data.detail.map((item: { msg: string }) => item.msg).join("; ") :
        "Request failed (" + response.status + ").", response.status);
  }
  return data as T;
}

export default function AuthConsole() {
  const [identity, setIdentity] = useState<Identity | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [register, setRegister] = useState(false);
  const [checking, setChecking] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const selected = organizations.find((org) => org.id === selectedId);

  const reload = useCallback(async () => {
    const rows = await api<Organization[]>("/api/organizations");
    setMembers([]);
    setLoading(true);
    setOrganizations(rows);
    setSelectedId((id) => rows.some((org) => org.id === id) ? id : rows[0]?.id ?? "");
  }, []);

  useEffect(() => {
    let active = true;
    void (async () => {
      try {
        const me = await api<Identity>("/api/auth/me");
        if (active) { setIdentity(me); await reload(); }
      } catch (failure) {
        if (active && failure instanceof Error && failure.message !== "Authentication required") setError(failure.message);
      } finally { if (active) setChecking(false); }
    })();
    return () => { active = false; };
  }, [reload]);

  useEffect(() => {
    if (!identity || !selectedId) return;
    let active = true;
    void api<Member[]>("/api/organizations/" + selectedId + "/members", {
      headers: { "X-Organization-ID": selectedId },
    }).then((rows) => { if (active) setMembers(rows); })
      .catch((failure: Error) => { if (active) setError(failure.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [selectedId, identity, organizations]);

  async function perform(action: () => Promise<void>) {
    setBusy(true); setError(""); setNotice("");
    try { await action(); }
    catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) {
        setIdentity(null); setOrganizations([]); setSelectedId(""); setMembers([]);
      }
      setError(failure instanceof Error ? failure.message : "Request failed.");
    }
    finally { setBusy(false); }
  }

  const headers = () => ({
    "Content-Type": "application/json", "X-Organization-ID": selectedId,
    "X-CSRF-Token": identity?.csrf_token ?? "",
  });
  const orgPath = "/api/organizations/" + selectedId;

  async function submitAuth(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    await perform(async () => {
      const credentials = { email: fields.get("email"), password: fields.get("password") };
      if (register) await api("/api/auth/register", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...credentials, display_name: fields.get("display_name"), organization_name: fields.get("organization_name") }),
      });
      const me = await api<Identity>("/api/auth/sign-in", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(credentials),
      });
      setIdentity(me); form.reset(); await reload();
    });
  }

  async function changeMember(member: Member, role: Role | null) {
    if (!role && !window.confirm("Remove " + member.display_name + " from this organization?")) return;
    await perform(async () => {
      await api(orgPath + "/members/" + member.user_id, {
        method: role ? "PATCH" : "DELETE", headers: headers(),
        ...(role ? { body: JSON.stringify({ role }) } : {}),
      });
      await reload(); setNotice(role ? "Role updated." : "Member removed.");
    });
  }

  return <main className="shell">
    <header className="topbar"><div className="brand"><span className="brand-icon">B</span><strong>BYOK <span className="muted">/ Control room</span></strong></div><span className="badge">F02 · Identity & tenancy</span></header>
    <div className="intro"><p className="eyebrow">UNIFIED AI GATEWAY</p><h1>Your organization, in one place.</h1><p className="muted">Test accounts, sessions, and organization permissions.</p></div>
    {error && <div className="message error" role="alert">{error}<button onClick={() => setError("")} aria-label="Dismiss error">×</button></div>}
    {notice && <div className="message success" role="status">{notice}</div>}
    {checking ? <section className="panel" role="status">Checking your session…</section> : !identity ? <section className="panel auth-panel">
      <div className="tabs"><button aria-pressed={!register} disabled={busy} onClick={() => { setRegister(false); setError(""); }}>Sign in</button><button aria-pressed={register} disabled={busy} onClick={() => { setRegister(true); setError(""); }}>Create account</button></div>
      <h2>{register ? "Create your workspace" : "Welcome back"}</h2>
      <p className="muted">{register ? "Create an account and your first organization." : "Sign in to manage your organizations."}</p>
      <form onSubmit={submitAuth}><fieldset disabled={busy}>
        {register && <><label>Display name<input name="display_name" required maxLength={100} autoComplete="name" /></label><label>Organization name<input name="organization_name" required maxLength={100} autoComplete="organization" /></label></>}
        <label>Email<input type="email" name="email" required autoComplete="username" /></label>
        <label>Password<input type="password" name="password" required minLength={register ? 12 : 1} maxLength={128} autoComplete={register ? "new-password" : "current-password"} /></label>
        {register && <p className="hint">Use 12–128 characters.</p>}
        <button className="primary" type="submit">{busy ? "Please wait…" : register ? "Create account & sign in" : "Sign in"}</button>
      </fieldset></form>
    </section> : <>
      <section className="panel account"><div><p className="eyebrow">SIGNED IN</p><strong>{identity.user.display_name}</strong><p className="muted">{identity.user.email}</p></div><div className="actions">
        <button disabled={busy} onClick={() => perform(async () => { setIdentity(await api<Identity>("/api/auth/me")); await reload(); setNotice("Permissions refreshed."); })}>Refresh</button>
        <button disabled={busy} onClick={() => perform(async () => {
          await api("/api/auth/sign-out", { method: "POST", headers: { "X-CSRF-Token": identity.csrf_token } });
          setIdentity(null); setOrganizations([]); setSelectedId(""); setMembers([]); setNotice("Signed out.");
        })}>Sign out</button>
      </div></section>
      <div className="workspace"><aside className="panel sidebar"><p className="eyebrow">WORKSPACE</p><label>Organization<select disabled={busy} value={selectedId} onChange={(event) => { setSelectedId(event.target.value); setMembers([]); setLoading(true); setError(""); setNotice(""); }}>
        {!organizations.length && <option value="">No organizations</option>}
        {organizations.map((org) => <option key={org.id} value={org.id}>{org.name} · {org.role}</option>)}
      </select></label><p className="hint">Your role applies to the selected organization.</p>
        {selected && <div className="role-note"><span className="badge">{selected.role}</span><p>{selected.role === "owner" ? "Manage settings, roles, members, and organization deletion." : selected.role === "admin" ? "Edit settings and remove viewer memberships." : "View organization settings and members."}</p></div>}
      </aside><div className="content">{!selected ? <section className="panel"><h2>No organization memberships</h2><p className="muted">Your account has no organizations. Invitations are not available yet.</p></section> : <>
        <section className="panel"><h2>Organization settings</h2><p className="hint mono">{selected.id}</p>
          <form onSubmit={(event) => { event.preventDefault(); const name = new FormData(event.currentTarget).get("organization_name"); void perform(async () => {
            await api(orgPath, { method: "PATCH", headers: headers(), body: JSON.stringify({ name }) });
            await reload(); setNotice("Organization saved.");
          }); }}><fieldset disabled={busy || selected.role === "viewer"}><label>Name<input key={selected.id + selected.name} name="organization_name" defaultValue={selected.name} required maxLength={100} /></label><button className="primary" type="submit">Save changes</button></fieldset></form>
        </section>
        <GatewayKeys key={selected.id} organizationId={selected.id} csrfToken={identity.csrf_token} role={selected.role} onBusyChange={setBusy} />
        <section className="panel"><div className="section-heading"><h2>Members</h2><span className="badge">{loading ? "Loading" : members.length + " members"}</span></div><p className="muted">Owners manage roles. Admins remove viewers. The last owner is protected.</p>
          <div className="table-wrap"><table><thead><tr><th>Member</th><th>Role</th><th>Actions</th></tr></thead><tbody>
            {members.map((member) => <tr key={member.user_id}><td><strong>{member.display_name}{member.user_id === identity.user.id ? " (you)" : ""}</strong><span className="member-email">{member.email}</span></td><td><select aria-label={"Role for " + member.display_name} value={member.role} disabled={busy || selected.role !== "owner"} onChange={(event) => { void changeMember(member, event.target.value as Role); }}><option value="owner">Owner</option><option value="admin">Admin</option><option value="viewer">Viewer</option></select></td><td><button className="danger-text" disabled={busy || !(selected.role === "owner" || (selected.role === "admin" && member.role === "viewer"))} onClick={() => { void changeMember(member, null); }}>Remove</button></td></tr>)}
          </tbody></table></div>{loading && <p role="status">Loading members…</p>}<p className="hint">Showing up to 100 organizations and members. Invitations are deferred.</p>
        </section>
        {selected.role === "owner" && <section className="panel danger-zone"><h2>Delete organization</h2><p className="muted">Permanently delete this organization and its memberships. User accounts remain.</p><button className="danger-text" disabled={busy} onClick={() => {
          if (!window.confirm("Permanently delete " + selected.name + "? This cannot be undone.")) return;
          void perform(async () => { await api(orgPath, { method: "DELETE", headers: headers() }); await reload(); setNotice("Organization deleted."); });
        }}>Delete organization</button></section>}
      </>}</div></div>
    </>}
    <footer>Local development · <a href={apiUrl + "/docs"} target="_blank" rel="noreferrer">API reference</a></footer>
  </main>;
}
