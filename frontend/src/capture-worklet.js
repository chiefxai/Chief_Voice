class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.phase = 0;
    this.sum = 0;
    this.count = 0;
    this.frame = [];
  }
  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input) return true;
    for (const sample of input) {
      this.sum += sample;
      this.count++;
      this.phase += 24000 / sampleRate;
      while (this.phase >= 1) {
        const value = Math.max(-1, Math.min(1, this.sum / Math.max(1, this.count)));
        this.frame.push(value < 0 ? Math.round(value * 32768) : Math.round(value * 32767));
        this.phase--;
        this.sum = 0;
        this.count = 0;
        if (this.frame.length === 480) {
          const bytes = new ArrayBuffer(960);
          const view = new DataView(bytes);
          this.frame.forEach((n, i) => view.setInt16(i * 2, n, true));
          this.port.postMessage(bytes, [bytes]);
          this.frame = [];
        }
      }
    }
    return true;
  }
}
registerProcessor('voice-capture', CaptureProcessor);
