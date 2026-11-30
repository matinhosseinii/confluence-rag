import { useEffect, useState, type FormEvent } from 'react';
import { Api, ignored, message } from './api';
import type { AccessMode, Group, Role, Space, User } from './types';
import { modes, roles } from './types';

function GroupChoices({ groups, selected, onChange }: { groups: Group[]; selected: string[]; onChange: (ids: string[]) => void }) {
  return <fieldset><legend>گروه‌ها</legend>{!groups.length && <p>گروهی وجود ندارد.</p>}{groups.map(group => <label className="check" key={group.id}>
    <input type="checkbox" checked={selected.includes(group.id)} onChange={e => onChange(e.target.checked ? [...selected, group.id] : selected.filter(id => id !== group.id))} />{group.name}</label>)}</fieldset>;
}
export function SpaceForm({ api, space, onSaved }: { api: Api; space?: Space; onSaved: () => void }) {
  const [key, setKey] = useState(space?.key ?? '');
  const [name, setName] = useState(space?.name ?? '');
  const [description, setDescription] = useState(space?.description ?? '');
  const [mode, setMode] = useState<AccessMode>(space?.access_mode ?? 'private');
  const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      await api.json(space ? `/spaces/${space.id}` : '/spaces', space ? 'PATCH' : 'POST', { key, name, description: description || null, access_mode: mode });
      if (!space) { setKey(''); setName(''); setDescription(''); setMode('private'); }
      onSaved();
    } catch (e) { if (!ignored(e)) setError(message(e)); } finally { setBusy(false); }
  }
  return <form onSubmit={save}><h3>{space ? 'مشخصات و دسترسی فضا' : 'ساخت فضای تازه'}</h3>
    {error && <p role="alert">{error}</p>}
    <label>کلید فضا<input dir="ltr" required maxLength={50} pattern="[A-Za-z0-9_-]+" value={key} onChange={e => setKey(e.target.value)} /></label>
    <label>نام فضا<input required maxLength={200} value={name} onChange={e => setName(e.target.value)} /></label>
    <label>توضیح فضا<textarea maxLength={100000} value={description} onChange={e => setDescription(e.target.value)} /></label>
    <label>نوع دسترسی<select value={mode} onChange={e => setMode(e.target.value as AccessMode)}>{Object.entries(modes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    <button disabled={busy}>ذخیرهٔ فضا</button></form>;
}
export function Permissions({ api, path, page = false, onSaved }: { api: Api; path: string; page?: boolean; onSaved: () => void }) {
  const [groups, setGroups] = useState<Group[]>([]); const [ids, setIds] = useState<string[]>([]);
  const [enabled, setEnabled] = useState(false); const [loading, setLoading] = useState(true);
  const [ready, setReady] = useState(false); const [revision, setRevision] = useState(0);
  const [error, setError] = useState(''); const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError(''); setReady(false);
    Promise.all([api.all<Group>('/groups', controller.signal), api.request<{ group_ids: string[]; restriction_enabled?: boolean }>(path, { signal: controller.signal })]).then(([values, permissions]) => {
      if (controller.signal.aborted) return;
      setGroups(values); setIds(permissions.group_ids); setEnabled(permissions.restriction_enabled ?? false); setReady(true);
    }).catch(e => { if (!ignored(e)) setError(message(e)); }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, path, revision]);
  async function save(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try { await api.json(path, 'PUT', { group_ids: ids, ...(page ? { restriction_enabled: enabled } : {}) }); onSaved(); }
    catch (e) { if (!ignored(e)) setError(message(e)); } finally { setBusy(false); }
  }
  return <form onSubmit={save}><h3>{page ? 'محدودیت صفحه' : 'گروه‌های مجاز فضا'}</h3>
    {error && <p role="alert">{error}</p>}<button type="button" disabled={busy || loading} onClick={() => setRevision(r => r + 1)}>بارگیری دوبارهٔ مجوزها</button>{loading ? <p role="status">در حال بارگیری مجوزها…</p> : <>
      {page && <label className="check"><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />محدودیت مستقیم فعال است</label>}
      <p>محدودیت فعال با گروه‌های خالی، دسترسی همهٔ کاربران غیرمدیر را می‌بندد. مجوزهای فضا و والدها همچنان لازم‌اند.</p>
      <GroupChoices groups={groups} selected={ids} onChange={setIds} /><button disabled={busy || !ready}>ذخیرهٔ مجوزها</button></>}
  </form>;
}
export default function Admin({ api, onChanged }: { api: Api; onChanged: () => void }) {
  const [open, setOpen] = useState(false); const [revision, setRevision] = useState(0);
  const [users, setUsers] = useState<User[]>([]); const [groups, setGroups] = useState<Group[]>([]);
  const [userId, setUserId] = useState(''); const [groupId, setGroupId] = useState('');
  const [username, setUsername] = useState(''); const [password, setPassword] = useState('');
  const [role, setRole] = useState<Role>('viewer'); const [active, setActive] = useState(true);
  const [members, setMembers] = useState<string[]>([]); const [groupName, setGroupName] = useState('');
  const [busy, setBusy] = useState(false); const [error, setError] = useState(''); const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController(); setLoading(true); setError('');
    Promise.all([api.all<User>('/users', controller.signal), api.all<Group>('/groups', controller.signal)]).then(([u, g]) => {
      if (!controller.signal.aborted) { setUsers(u); setGroups(g); }
    }).catch(e => { if (!ignored(e)) { setUsers([]); setGroups([]); setError(message(e)); } }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, open, revision]);
  function chooseUser(id: string) {
    const user = users.find(u => u.id === id); setUserId(id); setUsername(user?.username ?? ''); setPassword('');
    setRole(user?.role ?? 'viewer'); setActive(user?.is_active ?? true); setMembers(user?.groups.map(g => g.id) ?? []);
  }
  async function action(task: () => Promise<unknown>) {
    setBusy(true); setError('');
    try { await task(); setPassword(''); setUserId(''); setUsername(''); setMembers([]); setGroupId(''); setGroupName(''); setRevision(r => r + 1); onChanged(); }
    catch (e) { if (!ignored(e)) setError(message(e)); } finally { setPassword(''); setBusy(false); }
  }
  return <details open={open} onToggle={e => setOpen(e.currentTarget.open)}><summary>مدیریت محلی</summary>
    <p>برای عملیات تکمیلی، مستندات API در نشانی <code dir="ltr">http://localhost:8000/docs</code> در دسترس است. گذرواژهٔ کوتاه‌تر از سیاست سرور پذیرفته نمی‌شود.</p>
    {open && <>{error && <p role="alert">{error}</p>}{loading && <p role="status">در حال بارگیری مدیریت…</p>}
      <button disabled={busy} onClick={() => { chooseUser(''); setGroupId(''); setGroupName(''); setRevision(r => r + 1); }}>تازه‌سازی مدیریت</button>
      <SpaceForm api={api} onSaved={onChanged} />
      <form onSubmit={e => { e.preventDefault(); void action(() => api.json(userId ? `/users/${userId}` : '/users', userId ? 'PATCH' : 'POST', {
        username, role, is_active: active, ...((password || !userId) ? { password } : {}),
      })); }}><h3>کاربران</h3>
        <label>کاربر برای ویرایش<select value={userId} disabled={busy || loading} onChange={e => chooseUser(e.target.value)}><option value="">کاربر تازه</option>{users.map(u => <option key={u.id} value={u.id}>{u.username}</option>)}</select></label>
        <label>نام کاربری جدید<input required maxLength={100} value={username} onChange={e => setUsername(e.target.value)} autoComplete="off" /></label>
        <label>گذرواژهٔ جدید<input type="password" required={!userId} maxLength={1024} autoComplete="new-password" value={password} onChange={e => setPassword(e.target.value)} /></label>
        <label>نقش<select value={role} onChange={e => setRole(e.target.value as Role)}>{Object.entries(roles).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <label className="check"><input type="checkbox" checked={active} onChange={e => setActive(e.target.checked)} />حساب فعال است</label>
        <p>تغییر گذرواژه یا غیرفعال‌سازی، نشست‌های کاربر را باطل می‌کند. از باقی‌ماندن یک مدیر فعال مطمئن شوید.</p>
        <button disabled={busy || loading}>ذخیرهٔ کاربر</button>
      </form>
      {userId && <form onSubmit={e => { e.preventDefault(); void action(() => api.json(`/users/${userId}/groups`, 'PUT', { group_ids: members })); }}>
        <h3>عضویت گروهی کاربر انتخابی</h3><GroupChoices groups={groups} selected={members} onChange={setMembers} /><button disabled={busy || loading}>ذخیرهٔ عضویت</button>
      </form>}
      <form onSubmit={e => { e.preventDefault(); void action(() => api.json(groupId ? `/groups/${groupId}` : '/groups', groupId ? 'PATCH' : 'POST', { name: groupName })); }}><h3>گروه‌ها</h3>
        <label>گروه برای ویرایش<select value={groupId} disabled={busy || loading} onChange={e => { setGroupId(e.target.value); setGroupName(groups.find(g => g.id === e.target.value)?.name ?? ''); }}><option value="">گروه تازه</option>{groups.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}</select></label>
        <label>نام گروه<input required maxLength={100} value={groupName} onChange={e => setGroupName(e.target.value)} /></label><button disabled={busy || loading}>ذخیرهٔ گروه</button>
        {groupId && <button type="button" disabled={busy || loading} onClick={() => { if (window.confirm('گروه حذف شود؟ گروه‌های دارای مجوز ممکن است قابل حذف نباشند.')) void action(() => api.json(`/groups/${groupId}`, 'DELETE')); }}>حذف گروه</button>}
      </form>
    </>}
  </details>;
}
