import { useEffect, useState, type FormEvent } from 'react';
import { Api, ignored, message } from './api';
import type { Session } from './types';
import { roles } from './types';
import Workspace from './Workspace';

export default function App() {
  const [api] = useState(() => new Api());
  const [session, setSession] = useState<Session | null>(null);
  const [restoring, setRestoring] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [revision, setRevision] = useState(0);
  api.onExpired = () => { setSession(null); setPassword(''); setError('نشست پایان یافته است؛ دوباره وارد شوید.'); };
  useEffect(() => {
    document.documentElement.lang = 'fa'; document.documentElement.dir = 'rtl';
    const controller = new AbortController();
    api.request<Session>('/auth/me', { signal: controller.signal }).then(value => {
      api.setSession(value); setSession(value);
    }).catch(e => { if (!ignored(e)) setError(message(e)); }).finally(() => {
      if (!controller.signal.aborted) setRestoring(false);
    });
    return () => controller.abort();
  }, [api]);
  async function login(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      const value = await api.json<Session>('/auth/login', 'POST', { username, password });
      api.setSession(value); setSession(value); setRevision(r => r + 1);
    } catch (e) { if (!ignored(e)) setError(message(e)); }
    finally { setPassword(''); setBusy(false); }
  }
  async function refresh() {
    setBusy(true); setError(''); api.clear(); setPassword('');
    // Unmount the workspace before restoring current permissions/role.
    setSession(null);
    try {
      const value = await api.request<Session>('/auth/me');
      api.setSession(value); setSession(value); setRevision(r => r + 1);
    } catch (e) { if (!ignored(e)) setError(message(e)); }
    finally { setBusy(false); }
  }
  async function logout() {
    setBusy(true); setError('');
    try { await api.json('/auth/logout', 'POST'); api.clear(); setSession(null); }
    catch (e) { if (!ignored(e)) setError(message(e)); }
    finally { setBusy(false); }
  }
  return <main>
    <header><h1>پایگاه دانش آزمایشی</h1><p>مستندات ساختگی فارسی</p></header>
    {error && <p role="alert">{error}</p>}
    {restoring ? <p role="status">در حال بازیابی نشست…</p> : session ? <>
      <div className="toolbar"><span>کاربر: <bdi>{session.username}</bdi> — {roles[session.role]}</span>
        <button disabled={busy} onClick={refresh}>تازه‌سازی نشست</button><button disabled={busy} onClick={logout}>خروج</button></div>
      <Workspace key={`${session.id}-${revision}`} api={api} user={session} onIdentityChanged={refresh} />
    </> : <form onSubmit={login} className="login">
      <h2>ورود</h2><label>نام کاربری<input autoComplete="username" required value={username} onChange={e => setUsername(e.target.value)} /></label>
      <label>گذرواژه<input type="password" autoComplete="current-password" required value={password} onChange={e => setPassword(e.target.value)} /></label>
      <button disabled={busy}>{busy ? 'در حال ارتباط…' : 'ورود به سامانه'}</button>
    </form>}
  </main>;
}
