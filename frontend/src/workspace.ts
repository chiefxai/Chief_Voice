const key = 'chiefvoice.workspace';
const previousLiveKey = 'chiefvoice.workspace.live';
export const defaultWorkspace = import.meta.env.VITE_CUSTOMER_ID || 'default';
export const customer = (() => {
  try {
    const selected = localStorage.getItem(key) || localStorage.getItem(previousLiveKey) || defaultWorkspace;
    if (!localStorage.getItem(key)) localStorage.setItem(key, selected);
    localStorage.removeItem(previousLiveKey);
    localStorage.removeItem('chiefvoice.workspace.test');
    localStorage.removeItem('chiefvoice.console.mode');
    for (let index = localStorage.length - 1; index >= 0; index--) {
      const storageKey = localStorage.key(index);
      if (storageKey?.startsWith('chiefvoice.test.')) localStorage.removeItem(storageKey);
    }
    return selected;
  } catch { return defaultWorkspace; }
})();

export function switchWorkspace(id: string) {
  if (id === customer) return;
  try { localStorage.setItem(key, id); } catch { return; }
  // Recreate queries and the event connection for the selected workspace.
  location.reload();
}
