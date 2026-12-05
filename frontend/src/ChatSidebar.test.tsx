import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { Api } from './api';
import ChatSidebar from './ChatSidebar';
import type { ChatMessage } from './types';

const conversation = { id: '11111111-1111-4111-8111-111111111111', created_at: '2026-01-01T00:00:00Z', expires_at: '2026-02-01T00:00:00Z' };
const turn = { sequence_number: 1, question: '<img src=x onerror=alert(1)>', created_at: '2026-01-01T00:00:00Z', unavailable: false,
  response: { status: 'answered', answer: '<script>alert(1)</script>\nپاسخ مستند [E1] [E2]', generation_source: 'llm', citations: [
    { citation_id: 'E1', document_type: 'page', document_id: '22222222-2222-4222-8222-222222222222',
      chunk_id: 'a'.repeat(64), title: 'راهنما', filename: null, heading_path: ['راهنما', 'ورود'], page_number: null, page_numbers: null },
    { citation_id: 'E2', document_type: 'attachment', document_id: '33333333-3333-4333-8333-333333333333',
      chunk_id: 'b'.repeat(64), title: null, filename: 'راهنمای-ورود.pdf', heading_path: [], page_number: 2, page_numbers: [2, 3] },
  ] } } satisfies ChatMessage;

function api() {
  const value = new Api();
  value.setSession({ id: 'u', username: 'u', role: 'viewer', is_active: true, groups: [], csrf_token: 'csrf' });
  return value;
}

it('creates lazily, sends one turn, paginates history, and renders answer as text', async () => {
  let submitted = false;
  const calls: { path: string; options: RequestInit }[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request, options: RequestInit = {}) => {
    const path = String(input).replace('/api/v1', ''); calls.push({ path, options });
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    if (path === '/ai/conversations') return json(conversation, 201);
    if (path === '/ai/ask') { submitted = true; return json(turn); }
    if (path.includes('after=0')) return json({ messages: submitted ? [turn] : [], next_after: submitted ? 1 : null });
    if (path.includes('after=1')) return json({ messages: [], next_after: null });
    return json({}, 404);
  }));
  const onPage = vi.fn().mockResolvedValue(undefined);
  render(<ChatSidebar api={api()} onPage={onPage} />);
  expect(calls).toHaveLength(0);
  fireEvent.click(screen.getByRole('button', { name: 'گفت‌وگو با پایگاه دانش' }));
  fireEvent.change(screen.getByLabelText('پرسش'), { target: { value: turn.question } });
  fireEvent.click(screen.getByRole('button', { name: 'ارسال' }));
  await screen.findByText(turn.response.answer, { normalizer: text => text });
  expect(screen.getByText('پاسخ کامل')).toBeTruthy();
  expect(screen.queryByText('answered')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'E1: راهنما ← ورود' }));
  expect(onPage).toHaveBeenCalledWith(turn.response.citations[0].document_id);
  expect(screen.getByRole('button', { name: 'E2: دریافت راهنمای-ورود.pdf — صفحهٔ ۲' })).toBeTruthy();
  expect(document.querySelector('script, img')).toBeNull();
  expect(calls.filter(call => call.path === '/ai/ask')).toHaveLength(1);
  expect(calls.some(call => call.path.includes('after=1'))).toBe(true);
  const ask = calls.find(call => call.path === '/ai/ask')!;
  expect(new Headers(ask.options.headers).get('Idempotency-Key')).toBeTruthy();
  expect(JSON.parse(String(ask.options.body))).toEqual({ conversation_id: conversation.id, question: turn.question });
});

it('withholds the POST answer when history refresh fails and honors withheld history on retry', async () => {
  const keys: string[] = [];
  let reads = 0;
  let failHistory!: (response: Response) => void;
  vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request, options: RequestInit = {}) => {
    const path = String(input).replace('/api/v1', '');
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    if (path === '/ai/conversations') return json(conversation, 201);
    if (path === '/ai/ask') {
      keys.push(new Headers(options.headers).get('Idempotency-Key')!);
      return json(turn);
    }
    if (path.includes('/messages?')) {
      reads += 1;
      if (reads === 1) return new Promise<Response>(resolve => { failHistory = resolve; });
      return json({ messages: [{ ...turn, unavailable: true, response: null }], next_after: null });
    }
    return json({}, 404);
  }));
  render(<ChatSidebar api={api()} onPage={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'گفت‌وگو با پایگاه دانش' }));
  fireEvent.change(screen.getByLabelText('پرسش'), { target: { value: turn.question } });
  fireEvent.click(screen.getByRole('button', { name: 'ارسال' }));
  await waitFor(() => expect(failHistory).toBeTypeOf('function'));
  expect(screen.queryByText(turn.response.answer, { normalizer: text => text })).toBeNull();
  expect(screen.queryByText('پاسخ کامل')).toBeNull();
  expect(screen.queryByRole('button', { name: /^E[12]:/ })).toBeNull();
  failHistory(new Response('{}', { status: 503, headers: { 'Content-Type': 'application/json' } }));
  await screen.findByRole('alert');
  expect(keys).toHaveLength(1);
  expect(reads).toBe(1);
  expect(screen.queryByText(turn.response.answer, { normalizer: text => text })).toBeNull();
  expect(screen.queryByText('پاسخ کامل')).toBeNull();
  expect(screen.queryByRole('button', { name: /^E[12]:/ })).toBeNull();
  expect((screen.getByLabelText('پرسش') as HTMLTextAreaElement).value).toBe(turn.question);

  fireEvent.click(screen.getByRole('button', { name: 'تلاش دوباره با همان درخواست' }));
  await screen.findByText('این پاسخ به‌دلیل تغییر دسترسی منابع نمایش داده نمی‌شود.');
  expect(keys).toHaveLength(2);
  expect(keys[1]).toBe(keys[0]);
  expect(reads).toBe(2);
  expect(screen.queryByText(turn.response.answer, { normalizer: text => text })).toBeNull();
  expect(screen.queryByText('پاسخ کامل')).toBeNull();
  expect(screen.queryByRole('button', { name: /^E[12]:/ })).toBeNull();
});

it('retains the idempotency key for manual retry and blocks duplicate sends', async () => {
  let asks = 0;
  const keys: string[] = []; let finish!: (response: Response) => void;
  vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request, options: RequestInit = {}) => {
    const path = String(input).replace('/api/v1', '');
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
    if (path === '/ai/conversations') return json(conversation, 201);
    if (path === '/ai/ask') {
      asks += 1; keys.push(new Headers(options.headers).get('Idempotency-Key')!);
      if (asks === 1) return new Promise<Response>(resolve => { finish = resolve; });
      return json(turn);
    }
    if (path.includes('/messages?')) return json({ messages: [turn], next_after: null });
    return json({}, 404);
  }));
  render(<ChatSidebar api={api()} onPage={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'گفت‌وگو با پایگاه دانش' }));
  fireEvent.change(screen.getByLabelText('پرسش'), { target: { value: 'پرسش' } });
  fireEvent.click(screen.getByRole('button', { name: 'ارسال' }));
  await waitFor(() => expect(finish).toBeTypeOf('function'));
  expect((screen.getByRole('button', { name: 'در حال دریافت پاسخ…' }) as HTMLButtonElement).disabled).toBe(true);
  finish(new Response('{}', { status: 503 }));
  fireEvent.click(await screen.findByRole('button', { name: 'تلاش دوباره با همان درخواست' }));
  await screen.findByText(turn.response.answer, { normalizer: text => text });
  expect(asks).toBe(2); expect(keys[1]).toBe(keys[0]);
});

it('aborts pending work and ignores late completion after New Chat', async () => {
  let finish!: (response: Response) => void;
  vi.stubGlobal('fetch', vi.fn(async (input: string | URL | Request) => {
    const path = String(input).replace('/api/v1', '');
    if (path === '/ai/conversations') return new Response(JSON.stringify(conversation));
    if (path === '/ai/ask') return new Promise<Response>(resolve => { finish = resolve; });
    return new Response(JSON.stringify({ messages: [turn], next_after: null }));
  }));
  render(<ChatSidebar api={api()} onPage={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: 'گفت‌وگو با پایگاه دانش' }));
  fireEvent.change(screen.getByLabelText('پرسش'), { target: { value: 'قدیمی' } });
  fireEvent.click(screen.getByRole('button', { name: 'ارسال' }));
  await waitFor(() => expect(finish).toBeTypeOf('function'));
  fireEvent.click(screen.getByRole('button', { name: 'گفت‌وگوی تازه' }));
  finish(new Response(JSON.stringify(turn), { headers: { 'Content-Type': 'application/json' } }));
  await waitFor(() => expect((screen.getByLabelText('پرسش') as HTMLTextAreaElement).value).toBe(''));
  expect(screen.queryByText(turn.response.answer, { normalizer: text => text })).toBeNull();
});
