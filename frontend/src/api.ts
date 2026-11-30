import type { Session } from './types';

export class ApiError extends Error {
  constructor(public status: number, public code = '') {
    super(status === 401 ? 'نام کاربری یا گذرواژه نادرست است یا نشست پایان یافته است.'
      : status === 403 ? 'اجازهٔ انجام این کار را ندارید. در صورت نیاز نشست را تازه‌سازی کنید.'
      : status === 404 ? 'مورد پیدا نشد یا دیگر به آن دسترسی ندارید.'
      : status === 409 ? 'اطلاعات تغییر کرده یا نام تکراری است؛ اطلاعات تازه را بارگیری کنید.'
      : status === 413 ? 'حجم فایل از حد مجاز بیشتر است.'
      : status === 422 ? 'اطلاعات یا فایل نامعتبر است؛ ورودی‌ها را بررسی کنید.'
      : status === 503 ? 'سرویس موقتاً در دسترس نیست؛ دوباره تلاش کنید.'
      : 'ارتباط با سامانه برقرار نشد. دوباره تلاش کنید.');
  }
}
export class StaleRequest extends Error {}
export class Api {
  private csrf = '';
  private generation = 0;
  onExpired = () => {};
  setSession(session: Session) { this.csrf = session.csrf_token; }
  clear() { this.csrf = ''; this.generation++; }
  async request<T>(path: string, options: RequestInit = {}, blob = false): Promise<T> {
    const generation = this.generation;
    const method = options.method ?? 'GET';
    const headers = new Headers(options.headers);
    if (!['GET', 'HEAD', 'OPTIONS'].includes(method) && path !== '/auth/login') {
      if (!this.csrf) throw new ApiError(403);
      headers.set('X-CSRF-Token', this.csrf);
    }
    let response: Response;
    try {
      response = await fetch(`/api/v1${path}`, { ...options, headers, credentials: 'same-origin', cache: 'no-store' });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') throw error;
      throw new ApiError(0);
    }
    if (generation !== this.generation) throw new StaleRequest();
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      if (generation !== this.generation) throw new StaleRequest();
      if (response.status === 401 && path !== '/auth/login') {
        this.clear(); this.onExpired();
      }
      throw new ApiError(response.status, data.error?.code);
    }
    if (response.status === 204) return undefined as T;
    const data = await (blob ? response.blob() : response.json());
    if (generation !== this.generation) throw new StaleRequest();
    return data as T;
  }
  json<T>(path: string, method: string, body?: unknown) {
    return this.request<T>(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  }
  async all<T>(path: string, signal?: AbortSignal) {
    const items: T[] = [];
    for (let offset = 0; ; offset += 100) {
      const batch = await this.request<T[]>(`${path}?offset=${offset}&limit=100`, { signal });
      items.push(...batch);
      if (batch.length < 100) return items;
    }
  }
}
export function ignored(error: unknown) {
  return error instanceof StaleRequest || (error instanceof DOMException && error.name === 'AbortError');
}
export function message(error: unknown) { return error instanceof ApiError ? error.message : 'عملیات انجام نشد. دوباره تلاش کنید.'; }
