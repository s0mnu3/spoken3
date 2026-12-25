/**
 * AudioWorkletProcessor: downsamples microphone Float32 frames to 16 kHz PCM16
 * and posts ~100 ms chunks (1600 samples = 3200 bytes) to the main thread.
 */
class PCM16DownsampleProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.targetRate = 16000;
    this.ratio = sampleRate / this.targetRate;
    this.buffer = [];
    this.chunkSamples = 1600; // 100 ms at 16 kHz
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const channel = input[0];

    // Simple linear-interpolated downsampling from native rate (typically 48 kHz) to 16 kHz
    let offset = 0;
    while (offset < channel.length) {
      const idx = Math.floor(offset);
      const frac = offset - idx;
      const s0 = channel[idx] || 0;
      const s1 = channel[Math.min(idx + 1, channel.length - 1)] || s0;
      const sample = s0 + (s1 - s0) * frac;
      const clamped = Math.max(-1, Math.min(1, sample));
      this.buffer.push(clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff);
      offset += this.ratio;
    }

    while (this.buffer.length >= this.chunkSamples) {
      const slice = this.buffer.splice(0, this.chunkSamples);
      const pcm16 = new Int16Array(slice.length);
      for (let i = 0; i < slice.length; i++) {
        pcm16[i] = slice[i];
      }
      this.port.postMessage(pcm16.buffer, [pcm16.buffer]);
    }

    return true;
  }
}

registerProcessor("pcm16-downsample-processor", PCM16DownsampleProcessor);
