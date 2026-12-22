// Keeps a long chat small: after an answer, and before a long pause lets the prompt cache expire, it asks
// `router.py slim --when ...` and starts Claude Code's own `/compact` when the answer says so. It also sets the size
// at which Claude Code compacts inside a long turn, for this session only, where the person has set none.
// Like the other files here it holds no rule and no number: the router decides, and its words are shown as they came.
import type { EngineInterface } from 'claude-code'

import { run } from './ask'

type Answer = {
  window: number
  compact: boolean
  why: string
  text: string
  instructions: string
  wait_ms: number
  idle_in_ms: number
}

let turn = 0 // goes up when a turn starts or ends: a wait that finds another number is out of date
let after = 0 // the chat's size right after its last compaction, 0 before the first
let isOurs = false // the window in the environment was set here
let idleTimer: { cancel: () => void } | null = null

const isAnswer = (value: unknown): value is Answer => {
  const one = value as Partial<Answer> | null

  return (
    typeof one === 'object' &&
    one !== null &&
    typeof one.window === 'number' &&
    typeof one.compact === 'boolean' &&
    typeof one.why === 'string' &&
    typeof one.text === 'string' &&
    typeof one.instructions === 'string' &&
    typeof one.wait_ms === 'number' &&
    typeof one.idle_in_ms === 'number'
  )
}

async function ask($: EngineInterface, when: 'start' | 'turn' | 'idle') {
  const { context, promptCache } = await $.session.usage()
  const tokens = context.tokens ?? 0
  const left =
    promptCache?.isWarm && promptCache.expiresAt !== undefined ? promptCache.expiresAt - (await $.clock.now()) : 0
  const env = isOurs ? '' : ((await $.env.get('CLAUDE_CODE_AUTO_COMPACT_WINDOW')) ?? '')
  const own = (await $.settings.read({ key: 'autoCompactWindow' })) ?? ''
  const out = await run($, [
    'slim',
    `--when=${when}`,
    `--tokens=${tokens}`,
    `--after=${after}`,
    `--expires-in=${Math.max(0, Math.floor(left / 1000))}`,
    ...(promptCache?.ttl === '1h' ? ['--hour-cache'] : []),
    `--env-window=${env}`,
    `--own-window=${String(own)}`,
    '--json',
  ])
  const answer: unknown = out === null ? null : JSON.parse(out)

  return isAnswer(answer) ? { answer, tokens } : null
}

// The window the router named, for this session only; taken out again when the feature is switched off.
async function keepWindow($: EngineInterface, window: number) {
  if (window > 0) {
    await $.env.set('CLAUDE_CODE_AUTO_COMPACT_WINDOW', String(window))
    isOurs = true
  } else if (isOurs) {
    await $.env.set('CLAUDE_CODE_AUTO_COMPACT_WINDOW', undefined)
    isOurs = false
  }
}

async function compact($: EngineInterface, answer: Answer, tokens: number) {
  const before = after

  after = 0
  $.ui.toast(answer.text)

  try {
    // The slash command, not `$.session.compact`: that one is refused in an IDE's session.
    await $.command.run({ command: 'compact', args: answer.instructions })
  } finally {
    if (after === 0) {
      after = before // it did not happen
    } else {
      await run($, ['slim', `--note=${answer.why}`, `--tokens=${tokens}`, `--after=${after}`, '--json'])
    }
  }
}

async function consider($: EngineInterface, when: 'turn' | 'idle') {
  const mine = turn
  const asked = await ask($, when)

  if (asked === null) {
    return
  }

  const { answer, tokens } = asked

  await keepWindow($, answer.window)

  if (answer.compact) {
    // A moment for the person to send the next prompt at once: then that comes first.
    await $.clock.sleep(answer.wait_ms)

    if (mine === turn) {
      await compact($, answer, tokens)
    }
  } else if (answer.idle_in_ms > 0 && mine === turn) {
    idleTimer?.cancel()
    idleTimer = $.clock.after(answer.idle_in_ms, () => {
      void quietly($, 'idle')
    })
  }
}

// Whatever fails (an older Claude Code, a one-shot run that cannot compact), the chat goes on as it would without this.
async function quietly($: EngineInterface, when: 'turn' | 'idle') {
  try {
    await consider($, when)
  } catch {
    // nothing to do
  }
}

export async function slimStart($: EngineInterface) {
  try {
    const asked = await ask($, 'start')

    if (asked !== null) {
      await keepWindow($, asked.answer.window)
    }
  } catch {
    // the next answer asks again
  }
}

export const slimTurnStarted = () => {
  turn += 1
  idleTimer?.cancel()
  idleTimer = null
}

export async function slimTurnEnded($: EngineInterface, isAnswered: boolean) {
  turn += 1

  if (isAnswered) {
    await quietly($, 'turn')
  }
}

export const slimCompacted = (tokensAfter: number | undefined) => {
  after = Math.max(1, tokensAfter ?? 1)
}
