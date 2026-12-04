import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Api, ApiError, ignored, message } from './api';
import type { Page, Session, Space } from './types';
import PagePanel from './PagePanel';
import Admin, { Permissions, SpaceForm } from './administration';
import ChatSidebar from './ChatSidebar';

// Iterative traversal avoids a JS call-stack limit for deep page hierarchies.
export function navigation(pages: Page[]) {
  const children = new Map<string | null, Page[]>();
  for (const page of pages) {
    const key = page.parent_id;
    const siblings = children.get(key);
    if (siblings) siblings.push(page); else children.set(key, [page]);
  }
  const stack = [...(children.get(null) ?? [])].reverse().map(page => ({ page, depth: 0 }));
  const result: { page: Page; depth: number }[] = [];
  const seen = new Set<string>();
  while (stack.length) {
    const item = stack.pop()!;
    if (seen.has(item.page.id)) continue;
    seen.add(item.page.id); result.push(item);
    for (const child of [...(children.get(item.page.id) ?? [])].reverse()) stack.push({ page: child, depth: item.depth + 1 });
  }
  return result;
}
export default function Workspace({ api, user, onIdentityChanged }: { api: Api; user: Session; onIdentityChanged: () => void }) {
  const [spaces, setSpaces] = useState<Space[]>([]);
  const [spaceId, setSpaceId] = useState('');
  const [pages, setPages] = useState<Page[]>([]);
  const [selected, setSelected] = useState('');
  const [creating, setCreating] = useState(false);
  const [parent, setParent] = useState('');
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [revision, setRevision] = useState(0);
  const [panelRevision, setPanelRevision] = useState(0);
  const citationTarget = useRef<{ spaceId: string; pageId: string } | null>(null);
  const write = user.role !== 'viewer';
  const space = spaces.find(s => s.id === spaceId);
  function failure(e: unknown) {
    if (ignored(e)) return;
    setError(message(e));
    if (e instanceof ApiError && [403, 404].includes(e.status)) {
      setSelected(''); setPages([]); setCreating(false); setSpaceId(''); setSpaces([]); setRevision(r => r + 1);
    }
  }
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError('');
    api.all<Space>('/spaces', controller.signal).then(values => {
      if (!controller.signal.aborted) setSpaces(values);
    }).catch(failure).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, revision]);
  useEffect(() => {
    setPages([]); setSelected(''); setCreating(false);
    if (!spaceId) return;
    const controller = new AbortController(); setLoading(true); setError('');
    api.all<Page>(`/spaces/${spaceId}/pages`, controller.signal).then(values => {
      if (!controller.signal.aborted) {
        setPages(values);
        const target = citationTarget.current;
        if (target?.spaceId === spaceId && values.some(page => page.id === target.pageId)) {
          setSelected(target.pageId); setPanelRevision(r => r + 1); citationTarget.current = null;
        }
      }
    }).catch(failure).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [api, spaceId, revision]);
  async function openCitation(pageId: string) {
    setError('');
    try {
      const page = await api.request<Page>(`/pages/${pageId}`);
      citationTarget.current = { spaceId: page.space_id, pageId: page.id };
      setCreating(false);
      if (spaceId === page.space_id && pages.some(item => item.id === page.id)) {
        citationTarget.current = null; setSelected(page.id); setPanelRevision(r => r + 1);
      } else if (spaceId === page.space_id) {
        setRevision(r => r + 1);
      } else setSpaceId(page.space_id);
    } catch (e) { failure(e); }
  }
  async function create(event: FormEvent) {
    event.preventDefault(); setSaving(true); setError('');
    try {
      await api.json<Page>(`/spaces/${spaceId}/pages`, 'POST', { title, content, parent_id: parent || null });
      setCreating(false); setTitle(''); setContent(''); setParent(''); setRevision(r => r + 1);
    } catch (e) { failure(e); } finally { setSaving(false); }
  }
  return <>
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">در حال بارگیری…</p>}
    <div className="layout"><aside aria-label="راهبری پایگاه دانش">
      <label>فضا<select value={spaceId} onChange={e => { setSelected(''); setCreating(false); setSpaceId(e.target.value); }}>
        <option value="">انتخاب فضا</option>{spaces.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
      {!loading && !spaces.length && <p>فضای قابل دسترسی وجود ندارد.</p>}
      <button disabled={saving} onClick={() => { setSelected(''); setPages([]); setCreating(false); setRevision(r => r + 1); }}>تازه‌سازی فهرست</button>
      {space && <><h2>{space.name}</h2>{write && <button onClick={() => { setSelected(''); setCreating(true); setTitle(''); setContent(''); setParent(''); }}>صفحهٔ جدید</button>}
        {!loading && !pages.length && <p>صفحه‌ای وجود ندارد.</p>}
        <nav aria-label="صفحه‌ها">{navigation(pages).map(({ page, depth }) => <button key={page.id} style={{ marginInlineStart: `${Math.min(depth, 8) * .6}rem` }}
          aria-current={selected === page.id ? 'page' : undefined} onClick={() => { setCreating(false); setSelected(page.id); setPanelRevision(r => r + 1); }}>{page.title}</button>)}</nav>
      </>}
    </aside><section aria-label="محتوای صفحه">
      {creating ? <form onSubmit={create}><h2>ساخت صفحه</h2>
        <label>والد<select value={parent} onChange={e => setParent(e.target.value)}><option value="">ریشهٔ فضا</option>
          {navigation(pages).map(({ page, depth }) => <option key={page.id} value={page.id}>{'—'.repeat(Math.min(depth, 8))} {page.title}</option>)}</select></label>
        <label>عنوان<input required maxLength={300} value={title} onChange={e => setTitle(e.target.value)} /></label>
        <label>متن Markdown<textarea maxLength={2000000} value={content} onChange={e => setContent(e.target.value)} /></label>
        <button disabled={saving}>{saving ? 'در حال ذخیره…' : 'ساخت صفحه'}</button><button type="button" disabled={saving} onClick={() => setCreating(false)}>انصراف</button>
      </form> : selected ? <PagePanel key={`${selected}-${panelRevision}`} api={api} id={selected} write={write} onError={failure}
        onChanged={() => { setSelected(''); setPages([]); setRevision(r => r + 1); }} /> : <p>یک فضا و صفحه را انتخاب کنید.</p>}
      {user.role === 'admin' && space && <details><summary>مدیریت فضای انتخابی</summary>
        <SpaceForm key={`${space.id}-${revision}`} api={api} space={space} onSaved={() => setRevision(r => r + 1)} />
        <Permissions api={api} path={`/spaces/${space.id}/permissions`} onSaved={() => setRevision(r => r + 1)} />
        {selected && <Permissions key={selected} api={api} path={`/pages/${selected}/restrictions`} page onSaved={() => { setSelected(''); setRevision(r => r + 1); }} />}
      </details>}
    </section></div>
    {user.role === 'admin' && <Admin api={api} onChanged={onIdentityChanged} />}
    <ChatSidebar api={api} onPage={openCitation} />
  </>;
}
