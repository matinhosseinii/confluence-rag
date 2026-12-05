import { useRef, useState, type FormEvent } from 'react';
import { Api, ApiError, ignored, message } from './api';
import type { AnswerStatus, ChatHistory, ChatMessage, Citation, Conversation } from './types';

type Retry = { conversationId: string; question: string; key: string };
const statusText: Record<AnswerStatus, string> = {
  answered: 'پاسخ کامل', partial: 'پاسخ جزئی', conflicting_evidence: 'منابع متعارض',
  insufficient_evidence: 'شواهد کافی نیست', clarification: 'نیاز به روشن‌سازی',
};

function requestKey() {
  return globalThis.crypto?.randomUUID?.() ?? `chat-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

export default function ChatSidebar({ api, onPage }: {
  api: Api; onPage: (pageId: string) => Promise<void>;
}) {
  const [collapsed, setCollapsed] = useState(true);
  const [conversationId, setConversationId] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState<Retry | null>(null);
  const controller = useRef<AbortController | null>(null);
  const revision = useRef(0);

  async function history(id: string, signal?: AbortSignal) {
    const all: ChatMessage[] = []; let after = 0;
    for (;;) {
      const page = await api.request<ChatHistory>(`/ai/conversations/${id}/messages?after=${after}&limit=20`, { signal });
      all.push(...page.messages);
      if (page.next_after === null) return all;
      if (page.next_after <= after) throw new Error('history cursor did not advance');
      after = page.next_after;
    }
  }

  async function toggle() {
    if (!collapsed) { setCollapsed(true); return; }
    setCollapsed(false); setError('');
    if (!conversationId) return;
    const ownRevision = revision.current; setRefreshing(true);
    try {
      const current = await history(conversationId);
      if (ownRevision === revision.current) setMessages(current);
    } catch (e) {
      if (!ignored(e) && ownRevision === revision.current) setError(message(e));
    } finally { if (ownRevision === revision.current) setRefreshing(false); }
  }

  async function submit(request: Retry) {
    if (pending) return;
    const ownRevision = revision.current;
    const abort = new AbortController(); controller.current = abort;
    setPending(true); setError(''); setRetry(null);
    try {
      await api.request<ChatMessage>('/ai/ask', {
        method: 'POST', signal: abort.signal,
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': request.key },
        body: JSON.stringify({ conversation_id: request.conversationId, question: request.question }),
      });
      const current = await history(request.conversationId, abort.signal);
      if (ownRevision === revision.current) { setMessages(current); setDraft(''); }
    } catch (e) {
      if (!ignored(e) && ownRevision === revision.current) {
        const temporary = !(e instanceof ApiError) || e.status === 0 || e.status === 429 || e.status === 503;
        setError(temporary ? 'پاسخ سرویس نامشخص یا موقتاً ناممکن بود. می‌توانید همان درخواست را دوباره بفرستید.' : message(e));
        if (temporary) setRetry(request);
      }
    } finally {
      if (ownRevision === revision.current) setPending(false);
      if (controller.current === abort) controller.current = null;
    }
  }

  async function send(event: FormEvent) {
    event.preventDefault(); const question = draft;
    if (pending || !question.trim()) return;
    const ownRevision = revision.current; let id = conversationId;
    if (!id) {
      const abort = new AbortController(); controller.current = abort;
      setPending(true); setError('');
      try {
        const created = await api.request<Conversation>('/ai/conversations', {
          method: 'POST', signal: abort.signal, headers: { 'Content-Type': 'application/json' }, body: '{}',
        });
        if (ownRevision !== revision.current) return;
        id = created.id; setConversationId(id);
      } catch (e) {
        if (!ignored(e) && ownRevision === revision.current) setError(message(e));
        if (ownRevision === revision.current) setPending(false);
        return;
      }
      if (controller.current === abort) controller.current = null;
      if (ownRevision === revision.current) setPending(false);
    }
    await submit({ conversationId: id, question, key: requestKey() });
  }

  function newChat() {
    revision.current += 1; controller.current?.abort(); controller.current = null;
    setConversationId(''); setMessages([]); setDraft(''); setPending(false);
    setRefreshing(false); setError(''); setRetry(null);
  }

  async function download(citation: Citation) {
    setError('');
    try {
      const blob = await api.request<Blob>(`/attachments/${citation.document_id}/download`, {}, true);
      const url = URL.createObjectURL(blob); const anchor = document.createElement('a');
      anchor.href = url; anchor.download = citation.filename || 'document.pdf';
      document.body.append(anchor); anchor.click(); anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { if (!ignored(e)) setError(message(e)); }
  }

  return <>
    <button className="chat-toggle" aria-expanded={!collapsed} aria-controls="chat-sidebar" onClick={toggle}>
      {collapsed ? 'گفت‌وگو با پایگاه دانش' : 'بستن گفت‌وگو'}
    </button>
    {!collapsed && <aside id="chat-sidebar" className="chat-sidebar" aria-label="گفت‌وگو با پایگاه دانش" dir="rtl">
      <div className="chat-header"><h2>دستیار پایگاه دانش</h2><button onClick={newChat}>گفت‌وگوی تازه</button></div>
      {error && <p role="alert">{error}</p>}
      {refreshing ? <p role="status">در حال تازه‌سازی سابقه و دسترسی منابع…</p> :
        <div className="chat-transcript" aria-live="polite">
          {!messages.length && <p className="hint">پرسش خود را دربارهٔ مستندات مجاز بپرسید.</p>}
          {messages.map(item => <article className="chat-turn" key={item.sequence_number}>
            <p className="chat-question" dir="auto">{item.question}</p>
            {item.unavailable || !item.response ? <p className="chat-withheld">این پاسخ به‌دلیل تغییر دسترسی منابع نمایش داده نمی‌شود.</p> : <>
              <p className="chat-status">{statusText[item.response.status] ?? item.response.status}</p>
              <p className="chat-answer" dir="auto">{item.response.answer}</p>
              {!!item.response.citations.length && <ul className="chat-citations">{item.response.citations.map(citation =>
                <li key={citation.citation_id}>{citation.document_type === 'page' ?
                  <button onClick={() => onPage(citation.document_id)}>{citation.citation_id}: {citation.heading_path.join(' ← ') || citation.title || 'صفحه'}</button> :
                  <button onClick={() => download(citation)}>{citation.citation_id}: دریافت {citation.filename || 'PDF'}{citation.page_number ? ` — صفحهٔ ${citation.page_number.toLocaleString('fa-IR')}` : ''}</button>}
                </li>)}</ul>}
            </>}
          </article>)}
        </div>}
      <form className="chat-form" onSubmit={send}>
        <label>پرسش<textarea dir="auto" maxLength={2000} value={draft} onChange={event => setDraft(event.target.value)} /></label>
        <button disabled={pending || !draft.trim()}>{pending ? 'در حال دریافت پاسخ…' : 'ارسال'}</button>
        {retry && <button type="button" disabled={pending} onClick={() => submit(retry)}>تلاش دوباره با همان درخواست</button>}
      </form>
    </aside>}
  </>;
}
