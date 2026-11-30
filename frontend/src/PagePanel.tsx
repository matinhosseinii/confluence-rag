import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Api, ApiError, ignored, message } from './api';
import type { Attachment, Page } from './types';

export default function PagePanel({ api, id, write, onError, onChanged }: {
  api: Api; id: string; write: boolean; onError: (error: unknown) => void; onChanged: () => void;
}) {
  const [page, setPage] = useState<Page | null>(null);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [editing, setEditing] = useState(false);
  const [conflict, setConflict] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const alive = useRef(true);
  const fileInput = useRef<HTMLInputElement>(null);
  useEffect(() => {
    alive.current = true;
    const controller = new AbortController(); setLoading(true); setPage(null); setAttachments([]); setError('');
    Promise.all([api.request<Page>(`/pages/${id}`, { signal: controller.signal }),
      api.all<Attachment>(`/pages/${id}/attachments`, controller.signal)]).then(([value, files]) => {
      if (controller.signal.aborted) return;
      setPage(value); setTitle(value.title); setContent(value.content); setAttachments(files); setConflict(false); setEditing(false);
    }).catch(e => {
      if (!controller.signal.aborted && !ignored(e)) { setError(message(e)); onError(e); }
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => { alive.current = false; controller.abort(); };
    // onError is supplied by the workspace and does not trigger data reloads.
  }, [api, id, revision]);
  function failed(e: unknown) {
    if (!alive.current || ignored(e)) return;
    setError(message(e));
    if (e instanceof ApiError && [403, 404].includes(e.status)) {
      setPage(null); setAttachments([]); setTitle(''); setContent(''); onError(e);
    }
  }
  async function save(event: FormEvent) {
    event.preventDefault(); if (!page) return; setBusy(true); setError('');
    try {
      const value = await api.json<Page>(`/pages/${id}`, 'PATCH', { expected_version: page.version, title, content });
      if (alive.current) { setPage(value); setEditing(false); onChanged(); }
    } catch (e) {
      if (alive.current && e instanceof ApiError && e.status === 409) {
        setConflict(true); setError('این صفحه تغییر کرده است. پیش از ویرایش دوباره، نسخهٔ تازه را بارگیری کنید. متن فعلی را در صورت نیاز کپی کنید.');
      } else failed(e);
    } finally { if (alive.current) setBusy(false); }
  }
  async function removePage() {
    if (!window.confirm('این صفحه، همهٔ زیرصفحه‌ها و پیوست‌های آن حذف شوند؟')) return;
    setBusy(true); setError('');
    try { await api.json(`/pages/${id}`, 'DELETE'); if (alive.current) onChanged(); }
    catch (e) { failed(e); } finally { if (alive.current) setBusy(false); }
  }
  async function upload(event: FormEvent) {
    event.preventDefault(); const file = fileInput.current?.files?.[0]; if (!file) return;
    setBusy(true); setError('');
    try {
      const body = new FormData(); body.append('file', file);
      await api.request(`/pages/${id}/attachments`, { method: 'POST', body });
      const files = await api.all<Attachment>(`/pages/${id}/attachments`);
      if (alive.current) { setAttachments(files); if (fileInput.current) fileInput.current.value = ''; }
    } catch (e) { failed(e); } finally { if (alive.current) setBusy(false); }
  }
  async function download(file: Attachment) {
    setBusy(true); setError('');
    try {
      const blob = await api.request<Blob>(`/attachments/${file.id}/download`, {}, true);
      if (!alive.current) return;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a'); anchor.href = url; anchor.download = file.filename;
      document.body.append(anchor); anchor.click(); anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { failed(e); } finally { if (alive.current) setBusy(false); }
  }
  async function removeFile(file: Attachment) {
    if (!window.confirm(`پیوست «${file.filename}» حذف شود؟`)) return;
    setBusy(true); setError('');
    try {
      await api.json(`/attachments/${file.id}`, 'DELETE');
      if (alive.current) setAttachments(files => files.filter(item => item.id !== file.id));
    } catch (e) { failed(e); } finally { if (alive.current) setBusy(false); }
  }
  return <article>
    {loading && <p role="status">در حال بارگیری صفحه…</p>}
    {error && <p role="alert">{error}</p>}
    {!loading && !page && <button onClick={() => setRevision(r => r + 1)}>تلاش دوباره</button>}
    {page && <>
      <h2>{page.title}</h2><p>نسخهٔ {page.version.toLocaleString('fa-IR')}</p>
      <div className="toolbar"><button disabled={busy} onClick={() => {
        if ((!editing || window.confirm('ویرایش ذخیره‌نشده کنار گذاشته شود؟'))) setRevision(r => r + 1);
      }}>بارگیری نسخهٔ تازه</button>
      {write && <><button disabled={busy || conflict} onClick={() => setEditing(true)}>ویرایش صفحه</button>
        <button disabled={busy} onClick={removePage}>حذف صفحه</button></>}</div>
      {editing ? <form onSubmit={save}>
        <label>عنوان<input required maxLength={300} value={title} onChange={e => setTitle(e.target.value)} /></label>
        <label>متن Markdown<textarea maxLength={2000000} value={content} onChange={e => setContent(e.target.value)} /></label>
        <button disabled={busy || conflict}>ذخیرهٔ صفحه</button><button type="button" disabled={busy} onClick={() => { setEditing(false); setTitle(page.title); setContent(page.content); }}>انصراف</button>
      </form> : <><p className="hint">متن اصلی Markdown؛ محتوای HTML اجرا نمی‌شود.</p><pre className="markdown" dir="auto">{page.content}</pre></>}
      <h3>پیوست‌های PDF</h3>
      {!attachments.length && <p>پیوستی وجود ندارد.</p>}
      <ul>{attachments.map(file => <li key={file.id}><bdi>{file.filename}</bdi> — {file.size_bytes.toLocaleString('fa-IR')} بایت
        <button disabled={busy} onClick={() => download(file)}>دریافت {file.filename}</button>
        {write && <button disabled={busy} onClick={() => removeFile(file)}>حذف {file.filename}</button>}</li>)}</ul>
      {write && <form onSubmit={upload}><label>فایل PDF<input ref={fileInput} type="file" accept="application/pdf,.pdf" required /></label>
        <p className="hint">فقط PDF معتبر و بدون رمز. سقف پیش‌فرض ۱۰ مگابایت است؛ مقدار تنظیم‌شدهٔ سرور ملاک است. جایگزینی با حذف و بارگذاری فایل تازه انجام می‌شود.</p>
        <button disabled={busy}>بارگذاری PDF</button></form>}
      {busy && <p role="status">در حال انجام عملیات؛ لطفاً صبر کنید…</p>}
    </>}
  </article>;
}
