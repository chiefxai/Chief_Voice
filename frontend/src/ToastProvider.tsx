import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { Alert, Snackbar } from '@mui/material';

type ToastSeverity = 'success' | 'error' | 'warning' | 'info';
type Toast = { id: number; message: string; severity: ToastSeverity };
type Notify = (message: string, severity?: ToastSeverity) => void;

const ToastContext = createContext<Notify | null>(null);

export function useToast() {
  const notify = useContext(ToastContext);
  if (!notify) throw new Error('useToast requires ToastProvider');
  return notify;
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [queue, setQueue] = useState<Toast[]>([]);
  const [open, setOpen] = useState(false);
  const nextId = useRef(0);
  const notify = useCallback<Notify>((message, severity = 'info') => {
    const toast = { id: ++nextId.current, message, severity };
    setQueue(current => [...current.slice(0, 5), toast]);
  }, []);
  const current = queue[0];

  // Open each queued message after the previous one has exited.
  useEffect(() => { if (current) setOpen(true); }, [current?.id]);
  function exited() {
    setQueue(items => items.slice(1));
  }
  return <ToastContext.Provider value={notify}>
    {children}
    {current && <Snackbar key={current.id} open={open} autoHideDuration={current.severity === 'error' ? 8000 : 4500}
      anchorOrigin={{ vertical: 'bottom', horizontal: 'right' }}
      onClose={(_, reason) => { if (reason !== 'clickaway') setOpen(false); }}
      slotProps={{ transition: { onExited: exited } }}
      sx={{ maxWidth: 'calc(100vw - 32px)' }}>
      <Alert severity={current.severity} variant="filled" role={current.severity === 'error' ? 'alert' : 'status'}
        onClose={() => setOpen(false)} sx={{ width: '100%', boxShadow: 4 }}>
        {current.message}
      </Alert>
    </Snackbar>}
  </ToastContext.Provider>;
}
