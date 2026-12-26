/** How loud a stream is, measured beside it: the sound itself is not touched. */

export interface Loudness {
  /** This instant, 0 to 1. */
  level(): number
  close(): void
}

/** Speech sits around a fifth of full scale. This brings an ordinary voice near the top. */
const GAIN = 4

/** Null where the browser cannot measure, which leaves the voice heard and the glow still. */
export function loudness(stream: MediaStream): Loudness | null {
  if (typeof AudioContext === 'undefined') return null
  const context = new AudioContext()
  const analyser = context.createAnalyser()
  analyser.fftSize = 512
  context.createMediaStreamSource(stream).connect(analyser)
  const samples = new Float32Array(analyser.fftSize)
  return {
    level() {
      analyser.getFloatTimeDomainData(samples)
      const power = samples.reduce((sum, sample) => sum + sample * sample, 0) / samples.length
      return Math.min(1, Math.sqrt(power) * GAIN)
    },
    close: () => void context.close(),
  }
}
