import { useEffect, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { apiWebSocketUrl, customer } from './api';
import { finishSpan, makeTraceContext, recordWebSocketConnection, startUiOperation } from './telemetry';

type LiveEvent = { type: string; session_id?: string };

export function useLiveCalls() {
  const client = useQueryClient();
  const [connected, setConnected] = useState(false);
  const [incomingId, setIncomingId] = useState<string | null>(null);
  useEffect(() => {
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let attempts = 0;
    const refresh = () => {
      void client.invalidateQueries({ queryKey: ['calls'] });
      void client.invalidateQueries({ queryKey: ['capacity'] });
    };
    const connect = () => {
      if (stopped) return;
      const connectionSpan = startUiOperation('calls', 'events_socket_connection');
      const connectionStartedAt = performance.now();
      let ready = false;
      let finished = false;
      const finishConnection = (outcome: 'ready' | 'closed' | 'failed') => {
        if (finished) return;
        finished = true;
        connectionSpan.setAttribute('websocket.outcome', outcome);
        recordWebSocketConnection('calls', outcome, performance.now() - connectionStartedAt);
        finishSpan(connectionSpan, outcome === 'failed');
      };
      socket = new WebSocket(apiWebSocketUrl('/customers/' + encodeURIComponent(customer) + '/events'));
      socket.onopen = () => {
        // Initial frame lets the service link its subscription span to this
        // browser connection without carrying any customer/session identifiers.
        socket?.send(JSON.stringify({ type: 'trace_context', ...makeTraceContext(connectionSpan) }));
      };
      socket.onmessage = event => {
        if (typeof event.data !== 'string') return;
        let message: LiveEvent;
        try { message = JSON.parse(event.data) as LiveEvent; } catch { return; }
        if (message.type === 'ready') {
          attempts = 0;
          ready = true;
          connectionSpan.addEvent('websocket.ready');
          setConnected(true);
          refresh();
        } else if (message.type === 'resync' || message.type.startsWith('call.')) {
          if (message.type === 'call.incoming' && message.session_id) setIncomingId(message.session_id);
          if (message.type === 'call.ended') setIncomingId(id => id === message.session_id ? null : id);
          refresh();
        }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        finishConnection(ready ? 'closed' : 'failed');
        if (stopped) return;
        setConnected(false);
        const delay = Math.min(15000, 1000 * 2 ** Math.min(attempts++, 4));
        retry = setTimeout(connect, delay + Math.random() * 400);
      };
    };
    connect();
    return () => {
      stopped = true;
      if (retry) clearTimeout(retry);
      socket?.close();
    };
  }, [client]);
  return { connected, incomingId, dismiss: () => setIncomingId(null) };
}
