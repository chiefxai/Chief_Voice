import workletUrl from './capture-worklet.js?url';
import type { Span } from '@opentelemetry/api';
import { finishSpan, makeTraceContext, recordWebSocketConnection, startUiOperation } from './telemetry';

export type VoiceWaveSpeaker = 'you' | 'agent';

const WAVE_BARS = 32;

function pcmWaveform(bytes: ArrayBuffer): number[] {
  const samples = new DataView(bytes);
  const total = Math.floor(bytes.byteLength / 2);
  return Array.from({ length: WAVE_BARS }, (_, bar) => {
    const start = Math.floor(bar * total / WAVE_BARS);
    const end = Math.max(start + 1, Math.floor((bar + 1) * total / WAVE_BARS));
    let peak = 0;
    for (let index = start; index < Math.min(end, total); index += 1) {
      peak = Math.max(peak, Math.abs(samples.getInt16(index * 2, true) / 32768));
    }
    return Math.min(1, peak * 1.35);
  });
}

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
  private inputAnalyser?: AnalyserNode;
  private waveformFrame = 0;
  private lastMeterAt = 0;
  private lastWaveformAt = 0;
  private assistantAudioUntil = 0;
  constructor(
    private onClosed: (reason?: string) => void,
    private onWaveform?: (speaker: VoiceWaveSpeaker, levels: number[]) => void,
  ) {}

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
      this.inputAnalyser = this.context.createAnalyser();
      this.inputAnalyser.fftSize = 256;
      source.connect(this.inputAnalyser);
      this.monitorInput(generation);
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
  setMuted(muted: boolean) {
    this.stream?.getAudioTracks().forEach(track => { track.enabled = !muted; });
  }
  private send(value: object) {
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify(value));
  }
  private play(bytes: ArrayBuffer) {
    const ctx = this.context;
    if (!ctx || bytes.byteLength % 2) return;
    const now = performance.now();
    this.assistantAudioUntil = now + 360;
    if (this.onWaveform && now - this.lastWaveformAt > 55) {
      this.lastWaveformAt = now;
      this.onWaveform('agent', pcmWaveform(bytes));
    }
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
  private monitorInput(generation: number) {
    const analyser = this.inputAnalyser;
    const onWaveform = this.onWaveform;
    if (!analyser || !onWaveform) return;
    const samples = new Uint8Array(analyser.fftSize);
    const update = (now: number) => {
      if (this.stopped || generation !== this.startGeneration || !this.context) return;
      if (now - this.lastMeterAt >= 70 && now > this.assistantAudioUntil) {
        this.lastMeterAt = now;
        analyser.getByteTimeDomainData(samples);
        const levels = Array.from({ length: WAVE_BARS }, (_, bar) => {
          const start = Math.floor(bar * samples.length / WAVE_BARS);
          const end = Math.max(start + 1, Math.floor((bar + 1) * samples.length / WAVE_BARS));
          let energy = 0;
          for (let index = start; index < Math.min(end, samples.length); index += 1) {
            const amplitude = (samples[index] - 128) / 128;
            energy += amplitude * amplitude;
          }
          return Math.min(1, Math.sqrt(energy / Math.max(1, end - start)) * 2.8);
        });
        onWaveform('you', levels);
      }
      this.waveformFrame = requestAnimationFrame(update);
    };
    this.waveformFrame = requestAnimationFrame(update);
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
    if (this.waveformFrame) cancelAnimationFrame(this.waveformFrame);
    this.waveformFrame = 0;
    this.inputAnalyser = undefined;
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
