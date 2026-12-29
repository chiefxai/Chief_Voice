export type GlobalToastSeverity = 'success' | 'error' | 'warning' | 'info';
export const GLOBAL_TOAST_EVENT = 'chiefvoice:global-toast';

export function emitGlobalToast(message: string, severity: GlobalToastSeverity = 'info') {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent(GLOBAL_TOAST_EVENT, { detail: { message, severity } }));
}
