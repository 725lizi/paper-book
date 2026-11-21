// 麦克风录音：既产出整段 WAV（兜底），也在说话过程中持续吐出 16k PCM 分片（流式识别用）。
//
// 为什么要分片：整段识别要等录音结束才开始，Vosk 大约 0.7 倍实时，说 3 秒就要
// 识别 2 秒多，2 秒门槛根本不可能达标。改成边说边上传后，识别几乎全部发生在
// “说”的过程中，说完只剩最后一小段。
const TARGET_RATE = 16000
// 0.3 秒一片：单片识别约 0.22 秒，留出上传和调度的余量，避免积压
const DEFAULT_CHUNK_SECONDS = 0.3


function mergeChunks(chunks) {
  const length = chunks.reduce((total, chunk) => total + chunk.length, 0)
  const result = new Float32Array(length)
  let offset = 0
  for (const chunk of chunks) {
    result.set(chunk, offset)
    offset += chunk.length
  }
  return result
}


function resample(samples, sourceRate, targetRate = TARGET_RATE) {
  if (sourceRate === targetRate) return samples
  const ratio = sourceRate / targetRate
  const length = Math.round(samples.length / ratio)
  const result = new Float32Array(length)
  for (let index = 0; index < length; index += 1) {
    const sourceIndex = index * ratio
    const left = Math.floor(sourceIndex)
    const right = Math.min(left + 1, samples.length - 1)
    const weight = sourceIndex - left
    result[index] = samples[left] * (1 - weight) + samples[right] * weight
  }
  return result
}


function floatToInt16(samples) {
  const result = new Int16Array(samples.length)
  for (let index = 0; index < samples.length; index += 1) {
    const value = Math.max(-1, Math.min(1, samples[index]))
    result[index] = value < 0 ? value * 0x8000 : value * 0x7fff
  }
  return result
}


function encodeWav(samples, sampleRate) {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buffer)
  const writeString = (offset, value) => {
    for (let index = 0; index < value.length; index += 1) {
      view.setUint8(offset + index, value.charCodeAt(index))
    }
  }
  writeString(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  writeString(8, 'WAVE')
  writeString(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  writeString(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  let offset = 44
  for (const sample of samples) {
    const value = Math.max(-1, Math.min(1, sample))
    view.setInt16(offset, value < 0 ? value * 0x8000 : value * 0x7fff, true)
    offset += 2
  }
  return new Uint8Array(buffer)
}


function bytesToBase64(bytes) {
  let binary = ''
  const block = 0x8000
  for (let index = 0; index < bytes.length; index += block) {
    binary += String.fromCharCode(...bytes.subarray(index, index + block))
  }
  return window.btoa(binary)
}


function toBase64(bytes) {
  return bytesToBase64(bytes)
}


/** Int16 PCM 转 base64，给 /api/m4/asr-chunk 用。 */
export function pcmToBase64(int16Samples) {
  const bytes = new Uint8Array(int16Samples.buffer, int16Samples.byteOffset, int16Samples.byteLength)
  return bytesToBase64(bytes)
}


export async function startWavRecording({ onChunk, chunkSeconds = DEFAULT_CHUNK_SECONDS } = {}) {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error('当前浏览器不支持麦克风录音。')
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
    },
  })
  const AudioContextClass = window.AudioContext || window.webkitAudioContext
  // 优先直接要 16k 的音频上下文：Vosk 只吃 16k，能拿到 16k 就不用重采样
  // （省 CPU，也避免线性插值带来的高频损失，识别更准）。浏览器不支持时退回默认采样率。
  let context
  try {
    context = new AudioContextClass({ sampleRate: TARGET_RATE })
  } catch {
    context = new AudioContextClass()
  }
  await context.resume()
  const source = context.createMediaStreamSource(stream)
  const processor = context.createScriptProcessor(4096, 1, 1)
  const silentGain = context.createGain()
  silentGain.gain.value = 0
  const chunks = []
  let pending = new Float32Array(0)
  const sourceRate = context.sampleRate
  const needSamples = Math.max(1, Math.round(sourceRate * chunkSeconds))

  processor.onaudioprocess = (event) => {
    const block = new Float32Array(event.inputBuffer.getChannelData(0))
    chunks.push(block)
    if (!onChunk) return
    // 按固定长度切片再重采样，保证分片之间不重叠、不丢样本
    const merged = new Float32Array(pending.length + block.length)
    merged.set(pending)
    merged.set(block, pending.length)
    let offset = 0
    while (merged.length - offset >= needSamples) {
      const slice = merged.slice(offset, offset + needSamples)
      onChunk(floatToInt16(resample(slice, sourceRate, TARGET_RATE)))
      offset += needSamples
    }
    pending = merged.slice(offset)
  }
  source.connect(processor)
  processor.connect(silentGain)
  silentGain.connect(context.destination)

  function stop() {
    // 收尾要快：先算好“尾部余量”，再异步关音频上下文。
    // 关上下文通常要几毫秒到几十毫秒，这段时间正好落在“话音结束”之后，
    // 会实打实抬高官方口径的延迟，所以不等它。
    processor.disconnect()
    source.disconnect()
    silentGain.disconnect()
    stream.getTracks().forEach((track) => track.stop())
    context.close().catch(() => {})

    const merged = mergeChunks(chunks)
    if (!merged.length) throw new Error('没有录到声音。')
    // 尾部不足一个分片的部分单独返回，由调用方以 final=true 发出去
    const remainder = pending.length ? floatToInt16(resample(pending, sourceRate, TARGET_RATE)) : null
    // 整段 WAV 只在“流式识别失败、退回整段上传”时才需要。这里返回一个函数而不是
    // 直接算好：流式成功的正常路径能省掉一次全量重采样 + base64 编码。
    const getWav = () => toBase64(encodeWav(resample(merged, sourceRate, TARGET_RATE), TARGET_RATE))
    return {
      remainder,
      getWav,
      durationMs: Math.round((merged.length / sourceRate) * 1000),
    }
  }

  return { stop, sampleRate: sourceRate }
}