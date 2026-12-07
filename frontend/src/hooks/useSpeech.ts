import { useEffect, useSyncExternalStore } from 'react'
import { toast } from 'sonner'
import { toSpeechText } from '../utils/speechText'

// 朗读回答（docs/15 CH-21）：只用浏览器本地语音（speechSynthesis），不发任何请求、不消耗平台资源。
//
// 全页同一时间只读一条，状态放在模块级单例里而不是某个组件的 state：消息列表里每条回答都有自己的
// 朗读按钮，各自持有状态的话会出现两条同时在读、按钮也互相不知道谁是"正在读的那条"。
// 组件用 useSyncExternalStore 订阅；快照返回原始值（number / boolean），不返回新对象，
// 否则每次订阅检查都判定"变了"，会无限重渲染。

type Listener = () => void

const listeners = new Set<Listener>()

// 正在朗读的消息 id（AssistantMessage 用它把按钮切成"停止朗读"）
let currentId: number | null = null
// 可用的本地中文语音；为 null 时视为"不支持朗读"
let localVoice: SpeechSynthesisVoice | null = null
let available = false
// 每次 speak / stop 自增：排队中的 utterance 回调先比对它，过期就丢弃。
// cancel() 会让被取消的 utterance 触发 onerror(interrupted/canceled)，不能当成朗读失败提示
let generation = 0
let voicesWatched = false

function synth(): SpeechSynthesis | null {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return null
  return window.speechSynthesis
}

function emit() {
  listeners.forEach((listener) => listener())
}

function setCurrent(next: number | null) {
  if (currentId === next) return
  currentId = next
  emit()
}

// 只认本地中文语音：localService 为真表示语音数据在本机、朗读内容不出浏览器。
// 云语音（localService=false）会把回答正文发到厂商服务器，对话里可能有内部资料，所以直接不用；
// 没有本地中文语音就当作不支持朗读，N 条回答都不显示朗读按钮。
function refreshVoice() {
  const s = synth()
  if (!s) return
  const chinese = s.getVoices().filter((voice) => voice.localService === true && voice.lang.toLowerCase().startsWith('zh'))
  // 优先普通话（zh-CN），其余中文语音（zh-TW / zh-HK）按浏览器给的顺序取第一个
  const next = chinese.find((voice) => /^zh[-_]cn/i.test(voice.lang)) ?? chinese[0] ?? null
  const nextAvailable = next !== null
  if (next !== localVoice || nextAvailable !== available) {
    localVoice = next
    available = nextAvailable
    emit()
  }
}

// Chrome 的 getVoices() 首次调用常返回空数组，voiceschanged 之后才有值：只挂一次监听，每次事件都重取
function watchVoices() {
  const s = synth()
  if (!s || voicesWatched) return
  voicesWatched = true
  refreshVoice()
  s.addEventListener('voiceschanged', refreshVoice)
}

function subscribe(listener: Listener) {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

// 单段最长字数：部分浏览器（Chrome）对很长的 utterance 会在中途停住，分段排队读最稳
const SPEECH_CHUNK_MAX = 200
// 句末标点：在这里断开，每段一个自然停顿
const SENTENCE_END = '。！？；!?;\n'
// 长句没有句末标点时，优先在这些位置断开，不把词组切成两半
const SOFT_BREAK = '，,、 '

function splitSentences(text: string): string[] {
  const out: string[] = []
  let buf = ''
  for (const ch of text) {
    buf += ch
    if (SENTENCE_END.includes(ch)) {
      out.push(buf)
      buf = ''
    }
  }
  if (buf) out.push(buf)
  return out
}

function splitForSpeech(text: string): string[] {
  const out: string[] = []
  for (const sentence of splitSentences(text)) {
    let rest = sentence
    while (rest.length > SPEECH_CHUNK_MAX) {
      const soft = Math.max(...[...SOFT_BREAK].map((ch) => rest.lastIndexOf(ch, SPEECH_CHUNK_MAX - 1)))
      // 找不到合适断点时按长度硬切；找到的话在标点后断开，读起来更自然
      const cut = soft > SPEECH_CHUNK_MAX / 2 ? soft + 1 : SPEECH_CHUNK_MAX
      out.push(rest.slice(0, cut))
      rest = rest.slice(cut)
    }
    if (rest) out.push(rest)
  }
  return out.map((part) => part.trim()).filter(Boolean)
}

// 依次读第 index 段；mine 是发起时的代次，被 speak / stop 取代后所有回调直接丢弃
function play(segments: string[], index: number, mine: number) {
  const s = synth()
  const voice = localVoice
  if (!s || !voice || mine !== generation) return
  if (index >= segments.length) {
    setCurrent(null)
    return
  }
  const utterance = new SpeechSynthesisUtterance(segments[index])
  utterance.voice = voice
  utterance.lang = voice.lang || 'zh-CN'
  utterance.onend = () => play(segments, index + 1, mine)
  utterance.onerror = (event) => {
    // 主动停止（stop / 换一条）时 cancel 会触发 interrupted / canceled，属预期，不提示
    if (mine !== generation) return
    if (event.error !== 'interrupted' && event.error !== 'canceled') toast.error('朗读失败')
    setCurrent(null)
  }
  s.speak(utterance)
}

export function speak(messageId: number, text: string) {
  const segments = splitForSpeech(toSpeechText(text))
  const s = synth()
  if (segments.length === 0 || !s) return
  watchVoices()
  if (!localVoice) return
  // 先停掉正在读的那条：旧 utterance 的 onerror 由 generation 丢弃，不会影响新的这条
  generation += 1
  const mine = generation
  s.cancel()
  setCurrent(messageId)
  play(segments, 0, mine)
}

export function stop() {
  generation += 1
  synth()?.cancel()
  setCurrent(null)
}

// 朗读能力与"当前在读哪条"：currentId 为 null 表示空闲
export function useSpeech() {
  const current = useSyncExternalStore(subscribe, () => currentId, () => null)
  const supported = useSyncExternalStore(subscribe, () => available, () => false)
  // 语音列表可能在组件挂载之后才就绪（Chrome），挂载时取一次并开始监听
  useEffect(() => {
    watchVoices()
  }, [])
  return { available: supported, currentId: current, speak, stop }
}
