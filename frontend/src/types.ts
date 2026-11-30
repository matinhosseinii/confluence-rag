export type Role = 'admin' | 'editor' | 'viewer';
export interface Group { id: string; name: string }
export interface User { id: string; username: string; role: Role; is_active: boolean; groups: Group[] }
export interface Session extends User { csrf_token: string }
export type AccessMode = 'private' | 'all_authenticated' | 'restricted';
export interface Space { id: string; key: string; name: string; description: string | null; access_mode: AccessMode }
export interface Page { id: string; space_id: string; parent_id: string | null; title: string; content: string; version: number; restriction_enabled: boolean }
export interface Attachment { id: string; filename: string; size_bytes: number }
export const roles: Record<Role, string> = { admin: 'مدیر', editor: 'ویرایشگر', viewer: 'خواننده' };
export const modes: Record<AccessMode, string> = { private: 'خصوصی؛ فقط مدیر', all_authenticated: 'همهٔ کاربران واردشده', restricted: 'گروه‌های مجاز' };
