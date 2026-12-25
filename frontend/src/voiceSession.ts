import workletUrl from './capture-worklet.js?url';
import type { Span } from '@opentelemetry/api';
import { finishSpan, makeTraceContext, recordWebSocketConnection, startUiOperation } from './telemetry';

export class VoiceSession {
  private context?: AudioContext;
  private stream?: MediaStream;
  private socket?: WebSocket;
  private nodes = new Set<AudioBufferSourceNode>();
  private next = 0;
  private generation = 0;
  private timers = new Set<ReturnType<typeof setTimeout>>();
  private stopped = false;
  private traceSpan?: Span;
  private traceStartedAt = 0;
  private traceFrameSent = false;
  private pipelineReady = false;
  private traceFinished = false;
  private startGeneration = 0;
  constructor(private onClosed: (reason?: string) => void) {}

  async start(url: string, waitForPipelineReady = false): Promise<boolean> {
    const generation = ++this.startGeneration;
    this.stopped = false;
    this.traceSpan = startUiOperation('agents', 'voice_session');
    this.traceStartedAt = performance.now();
    this.traceFrameSent = false;
    this.pipelineReady = !waitForPipelineReady;
    this.traceFinished = false;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      if (!this.isCurrent(generation)) {
        stream.getTracks().forEach(track => track.stop());
        return false;
      }
      this.stream = stream;
      this.context = new AudioContext();
      await this.context.resume();
      if (!this.isCurrent(generation)) return false;
      await this.context.audioWorklet.addModule(workletUrl);
      if (!this.isCurrent(generation)) return false;
      const source = this.context.createMediaStreamSource(stream);
      const capture = new AudioWorkletNode(this.context, 'voice-capture');
      const silent = this.context.createGain();
      silent.gain.value = 0;
      source.connect(capture).connect(silent).connect(this.context.destination);
      const socket = this.socket = new WebSocket(url);
      socket.binaryType = 'arraybuffer';
      let resolvePipelineReady!: () => void;
      const pipelineReady = new Promise<void>(resolve => { resolvePipelineReady = resolve; });
      capture.port.onmessage = (event: MessageEvent<ArrayBuffer>) => {
        // The backend links the trace first, then explicitly signals that its
        // speech pipeline is ready before caller audio is allowed through.
        if (this.traceFrameSent && this.pipelineReady && socket.readyState === WebSocket.OPEN && socket.bufferedAmount < 96000) socket.send(event.data);
      };
      socket.onmessage = event => {
        if (event.data instanceof ArrayBuffer) this.play(event.data);
        else if (typeof event.data === 'string') {
          const message = JSON.parse(event.data) as { type: string; name?: string };
          if (message.type === 'ready') {
            this.pipelineReady = true;
            resolvePipelineReady();
          } else if (message.type === 'clear') {
            this.clearPlayback();
            this.send({ type: 'audio_cleared' });
          } else if (message.type === 'checkpoint' && message.name) {
            const generation = this.generation;
            const delay = Math.max(0, (this.next - (this.context?.currentTime || 0)) * 1000);
            const timer = setTimeout(() => {
              this.timers.delete(timer);
              if (generation === this.generation) this.send({ type: 'checkpoint_reached', name: message.name });
            }, delay + 20);
            this.timers.add(timer);
          }
        }
      };
      socket.onclose = () => { resolvePipelineReady(); if (this.isCurrent(generation)) { this.endTrace('failed'); this.stop(); this.onClosed('Voice connection ended.'); } };
      socket.onerror = () => { resolvePipelineReady(); if (this.isCurrent(generation)) { this.endTrace('failed'); this.stop(); this.onClosed('Voice connection failed.'); } };
      await new Promise<void>((resolve, reject) => {
        socket.onopen = () => {
          if (!this.isCurrent(generation)) { socket.close(); resolve(); return; }
          const traceContext = this.traceSpan ? makeTraceContext(this.traceSpan) : {};
          socket.send(JSON.stringify({ type: 'trace_context', ...traceContext }));
          this.traceFrameSent = true;
          resolve();
        };
        socket.addEventListener('close', () => reject(new Error('Voice connection closed before opening.')), { once: true });
        socket.addEventListener('error', () => reject(new Error('Voice connection failed.')), { once: true });
      });
      if (waitForPipelineReady) {
        let readinessTimer: ReturnType<typeof setTimeout> | undefined;
        try {
          await Promise.race([
            pipelineReady,
            new Promise<never>((_, reject) => {
              readinessTimer = setTimeout(() => reject(new Error('Speech pipeline did not become ready.')), 110_000);
            }),
          ]);
        } finally {
          if (readinessTimer) clearTimeout(readinessTimer);
        }
        if (!this.pipelineReady) throw new Error('Voice connection ended before the speech pipeline was ready.');
      }
      return this.isCurrent(generation);
    } catch (error) {
      if (!this.stopped) {
        this.endTrace('failed');
        this.stop();
      }
      if (generation !== this.startGeneration) return false;
      throw error;
    }
  }
  private isCurrent(generation: number) {
    return generation === this.startGeneration && !this.stopped;
  }
  private send(value: object) {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(value));
  }
  private play(bytes: ArrayBuffer) {
    const ctx = this.context;
    if (!ctx || bytes.byteLength % 2) return;
    const view = new DataView(bytes);
    const buffer = ctx.createBuffer(1, bytes.byteLength / 2, 24000);
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) samples[i] = view.getInt16(i * 2, true) / 32768;
    const node = ctx.createBufferSource();
    node.buffer = buffer;
    node.connect(ctx.destination);
    const start = Math.max(ctx.currentTime + 0.025, this.next);
    this.next = start + buffer.duration;
    this.nodes.add(node);
    node.onended = () => { this.nodes.delete(node); node.disconnect(); };
    node.start(start);
  }
  private clearPlayback() {
    this.generation++;
    for (const node of this.nodes) { try { node.stop(); } catch { /* already ended */ } }
    this.nodes.clear();
    for (const timer of this.timers) clearTimeout(timer);
    this.timers.clear();
    this.next = 0;
  }
  stop() {
    this.startGeneration++;
    this.stopped = true;
    this.endTrace('closed');
    this.clearPlayback();
    this.socket?.close();
    this.stream?.getTracks().forEach(track => track.stop());
    if (this.context && this.context.state !== 'closed') void this.context.close();
  }
  private endTrace(outcome: 'closed' | 'failed') {
    if (this.traceFinished || !this.traceSpan) return;
    this.traceFinished = true;
    this.traceSpan.setAttribute('websocket.outcome', outcome);
    const duration = Math.max(0, performance.now() - this.traceStartedAt);
    recordWebSocketConnection('agents', outcome, duration);
    finishSpan(this.traceSpan, outcome === 'failed');
    this.traceSpan = undefined;
  }
}
