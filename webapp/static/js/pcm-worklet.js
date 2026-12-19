/* AudioWorklet：把麦克风单声道 Float32 切成固定帧，转成 16-bit PCM 发给主线程。
 * 帧长默认 1024 采样（48 kHz 下约 21.3 ms），兼顾实时性与消息开销。
 * 输入连到本节点、输出经零增益节点接 destination，仅用于驱动音频图，
 * 不会把麦克风原声直接放出来（避免啸叫）。
 */
class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const opts = (options && options.processorOptions) || {};
    const size = Number(opts.frameSize) || 1024;
    this.frameSize = Math.max(128, Math.min(4096, Math.round(size)));
    this.buf = new Float32Array(this.frameSize);
    this.n = 0;
  }

  process(inputs) {
    const input = inputs[0];
    const ch = input && input[0] ? input[0] : null;
    if (!ch) return true;
    let off = 0;
    while (off < ch.length) {
      const take = Math.min(ch.length - off, this.frameSize - this.n);
      this.buf.set(ch.subarray(off, off + take), this.n);
      this.n += take;
      off += take;
      if (this.n === this.frameSize) {
        const i16 = new Int16Array(this.frameSize);
        for (let i = 0; i < this.frameSize; i++) {
          let s = this.buf[i];
          if (s > 1) s = 1; else if (s < -1) s = -1;
          i16[i] = s < 0 ? Math.round(s * 32768) : Math.round(s * 32767);
        }
        this.port.postMessage(i16.buffer, [i16.buffer]);
        this.n = 0;
      }
    }
    return true;
  }
}

registerProcessor('pcm-capture-processor', PcmCaptureProcessor);
