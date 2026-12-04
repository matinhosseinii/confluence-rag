export type Role = 'admin' | 'editor' | 'viewer';
export interface Group { id: string; name: string }
export interface User { id: string; username: string; role: Role; is_active: boolean; groups: Group[] }
export interface Session extends User { csrf_token: string }
export type AccessMode = 'private' | 'all_authenticated' | 'restricted';
export interface Space { id: string; key: string; name: string; description: string | null; access_mode: AccessMode }
export interface Page { id: string; space_id: string; parent_id: string | null; title: string; content: string; version: number; restriction_enabled: boolean }
export interface Attachment { id: string; filename: string; size_bytes: number }
export type AnswerStatus = 'complete' | 'partial' | 'conflicting_evidence' | 'insufficient_evidence' | 'clarification';
export interface Citation {
  citation_id: string; document_type: 'page' | 'attachment'; document_id: string;
  chunk_id: string; title: string | null; filename: string | null; heading_path: string[];
  page_number: number | null; page_numbers: number[] | null;
}
export interface ChatResponse { status: AnswerStatus; answer: string; generation_source: 'llm' | 'system'; citations: Citation[] }
export interface ChatMessage { sequence_number: number; question: string; created_at: string; unavailable: boolean; response: ChatResponse | null }
export interface Conversation { id: string; created_at: string; expires_at: string }
export interface ChatHistory { messages: ChatMessage[]; next_after: number | null }
export const roles: Record<Role, string> = { admin: 'مدیر', editor: 'ویرایشگر', viewer: 'خواننده' };
export const modes: Record<AccessMode, string> = { private: 'خصوصی؛ فقط مدیر', all_authenticated: 'همهٔ کاربران واردشده', restricted: 'گروه‌های مجاز' };
