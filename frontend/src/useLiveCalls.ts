import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';

const REFRESH_INTERVAL_MS = 15_000;

export function useLiveCalls() {
  const client = useQueryClient();
  useEffect(() => {
    const refresh = () => {
      void client.invalidateQueries({ queryKey: ['calls-summary'] });
      void client.invalidateQueries({ queryKey: ['capacity'] });
    };
    const timer = window.setInterval(refresh, REFRESH_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [client]);

  return { incomingId: null };
}
