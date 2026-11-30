import { describe, it, expect, vi } from 'vitest';
import { Api, ApiError, StaleRequest } from './api';
import type { Session } from './types';
const session = { csrf_token: 'csrf-test' } as Session;

describe('API security and errors', () => {
  it('uses relative URLs, same-origin credentials and CSRF only for unsafe methods', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response('{}'));
    vi.stubGlobal('fetch', fetcher);
    const api = new Api(); api.setSession(session);
    await api.json('/pages/id', 'PATCH', { expected_version: 1 });
    const [url, options] = fetcher.mock.calls[0];
    expect(url).toBe('/api/v1/pages/id');
    expect(options.credentials).toBe('same-origin');
    expect(options.headers.get('X-CSRF-Token')).toBe('csrf-test');
    expect(options.headers.get('Authorization')).toBeNull();
    fetcher.mockResolvedValueOnce(new Response('{}'));
    await api.request('/auth/me');
    expect(fetcher.mock.calls[1][1].headers.get('X-CSRF-Token')).toBeNull();
  });
  it('does not set multipart Content-Type itself', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response('{}')); vi.stubGlobal('fetch', fetcher);
    const api = new Api(); api.setSession(session);
    const body = new FormData(); body.append('file', new File(['pdf'], 'a.pdf'));
    await api.request('/pages/id/attachments', { method: 'POST', body });
    expect(fetcher.mock.calls[0][1].headers.get('Content-Type')).toBeNull();
    expect(fetcher.mock.calls[0][1].body).toBe(body);
  });
  it('clears session on 401 and rejects later mutations', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 401 })));
    const api = new Api(); api.setSession(session); api.onExpired = vi.fn();
    await expect(api.request('/spaces')).rejects.toBeInstanceOf(ApiError);
    expect(api.onExpired).toHaveBeenCalledOnce();
    await expect(api.json('/pages/id', 'DELETE')).rejects.toMatchObject({ status: 403 });
  });
  it('rejects late data from a cleared session', async () => {
    let resolve!: (value: Response) => void;
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => new Promise<Response>(r => { resolve = r; })));
    const api = new Api(); const pending = api.request('/spaces'); api.clear(); resolve(new Response('[]'));
    await expect(pending).rejects.toBeInstanceOf(StaleRequest);
  });
  it.each([false, true])('rejects a late decoded body after session replacement (PDF: %s)', async blob => {
    const response = new Response('{}');
    let finish!: (value: never) => void;
    const decoding = vi.spyOn(response, blob ? 'blob' : 'json').mockImplementation(
      () => new Promise<never>(resolve => { finish = resolve; }));
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
    const api = new Api(); api.setSession(session);
    const pending = api.request('/private-document', {}, blob);
    await Promise.resolve();
    expect(decoding).toHaveBeenCalledOnce();
    api.clear(); api.setSession({ ...session, csrf_token: 'replacement-csrf' });
    finish((blob ? new Blob(['private bytes']) : { content: 'private body' }) as never);
    await expect(pending).rejects.toBeInstanceOf(StaleRequest);
  });
  it('handles empty logout responses', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    const api = new Api(); api.setSession(session);
    await expect(api.json('/auth/logout', 'POST')).resolves.toBeUndefined();
  });
  it.each([403, 404, 409, 413, 422, 503])('sanitizes HTTP %s', async status => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { message: 'SECRET' } }), { status })));
    const api = new Api();
    try { await api.request('/spaces'); expect.unreachable(); }
    catch (error) { expect(error).toBeInstanceOf(ApiError); expect((error as Error).message).not.toContain('SECRET'); }
  });
  it('reads every pagination batch', async () => {
    const fetcher = vi.fn().mockResolvedValueOnce(new Response(JSON.stringify(Array.from({ length: 100 }, (_, id) => ({ id })))))
      .mockResolvedValueOnce(new Response('[{"id":100}]'));
    vi.stubGlobal('fetch', fetcher);
    expect(await new Api().all('/spaces')).toHaveLength(101);
    expect(fetcher.mock.calls[1][0]).toBe('/api/v1/spaces?offset=100&limit=100');
  });
});
