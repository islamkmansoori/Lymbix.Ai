// Asks `scripts/router.py` and keeps what it answered. Two of its commands are run from here and no other:
// `routing` (is routing on in this folder, the row's words, the switch) and `live` (the board).
// Nothing in this file decides or words anything, except the one sentence shown when no Python answers.
import type { EngineInterface } from 'claude-code'

import type { Chips, Live, Pulse, Routing } from '../types'
import { getRow, keepLive, keepRouting, keepTrouble } from './state'

const PYTHONS: readonly (readonly string[])[] = [['python3'], ['python'], ['py', '-3']]
// The one sentence this module words itself: there is nobody else to word it when no Python answers.
// The one sentence the module words itself. It has to be true whether Python is missing, hangs, or answers nonsense.
const NO_PYTHON =
  'Lymbix is not working: its router did not answer (it needs Python 3.9 or later), so agents (subagents) may not be routed.'
// How long one answer may take, in milliseconds.
const ROUTING_LIMIT = 10000
const LIVE_LIMIT = 5000

let python: readonly string[] | null = null // the first Python that answered
let session = '' // the last session id the engine gave
let transcript = '' // the last transcript file the engine named
let line: Promise<unknown> = Promise.resolve() // the calls, one behind the other

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

// Whether an answer of `routing --json` holds what the row is drawn from.
const isRouting = (value: unknown): value is Routing =>
  isRecord(value) &&
  typeof value.value === 'string' &&
  typeof value.name === 'string' &&
  Array.isArray(value.choices) &&
  Array.isArray(value.explain) &&
  isRecord(value.flip) &&
  isRecord(value.words)

// Whether an answer of `live --json` holds what the board is drawn from.
const isBoard = (value: unknown): value is Live['board'] =>
  isRecord(value) && Array.isArray(value.columns) && Array.isArray(value.rows)

// Whether `pulse` of `live --json` is well formed: an array of strings and two numbers.
const isPulse = (value: unknown): value is Pulse =>
  isRecord(value) &&
  Array.isArray(value.lines) &&
  value.lines.every(one => typeof one === 'string') &&
  typeof value.ms === 'number' &&
  typeof value.for_ms === 'number'

const isChip = (value: unknown) => isRecord(value) && typeof value.text === 'string' && typeof value.tone === 'string'

const isMarks = (value: unknown) => Array.isArray(value) && value.every(one => typeof one === 'string')

// Whether `chips` of either answer is well formed: the two chips (the second may be null), marks as arrays of
// strings, and two numbers.
const isChips = (value: unknown): value is Chips =>
  isRecord(value) &&
  isChip(value.main) &&
  (value.agents === null || isChip(value.agents)) &&
  Array.isArray(value.frames) &&
  value.frames.every(isMarks) &&
  isMarks(value.steady) &&
  typeof value.ms === 'number' &&
  typeof value.for_ms === 'number'

// The routing answer as it is kept: `chips` that is not well formed is left out, and the rest stays.
const tidy = (answer: Routing): Routing => {
  if (answer.chips === undefined || isChips(answer.chips)) {
    return answer
  }

  const { chips: _left, ...rest } = answer

  return rest
}

// The label the router sent with its reason, when it sent one.
const labelOf = (answer: Record<string, unknown>) =>
  isRecord(answer.words) && typeof answer.words.broken === 'string' ? answer.words.broken : ''

const parse = (out: string | null): unknown => {
  try {
    return out === null ? null : JSON.parse(out)
  } catch {
    return null
  }
}

// The session and its transcript file, asked for each time: a cleared chat is another session.
async function where($: EngineInterface) {
  try {
    session = await $.session.id()
  } catch {
    // the last one known stands
  }

  try {
    const path = (await $.session.info()).transcriptPath

    if (typeof path === 'string' && path !== '') {
      transcript = path
    }
  } catch {
    // an older Claude Code cannot say: the router then works the file out from the session
  }

  return {
    session: session === '' ? [] : ['--session', session],
    transcript: transcript === '' ? [] : ['--transcript', transcript],
  }
}

async function once($: EngineInterface, args: readonly string[]) {
  const script = `${$.plugin.root}/scripts/router.py`
  const timeoutMs = args[0] === 'live' ? LIVE_LIMIT : ROUTING_LIMIT

  for (const py of python ? [python] : PYTHONS) {
    try {
      const ran = await $.process.run([...py, '-I', script, ...args], { timeoutMs })

      if (ran.exitCode <= 2 && ran.stdout.trim() !== '') {
        python = py

        return ran.stdout
      }
    } catch {
      // this Python is not here, or it did not answer in time: try the next one
    }
  }

  return null
}

// Runs `router.py <args>` with the first Python that answers and gives back what it printed, or `null`.
// Never throws, and never runs two at once: a call waits for the one before it.
export async function run($: EngineInterface, args: readonly string[]) {
  const mine = line.then(() => once($, args)).catch(() => null)

  line = mine

  return mine
}

// What a slash command answers with: the router's own text. The router names its command line (`routing off`);
// here the person types a slash command.
export function inWords(out: string | null) {
  return out === null ? NO_PYTHON : out.trim().replace(/`routing (on|off)`/g, '`/routing $1`')
}

// Asks how routing stands in this folder, after switching when `change` is given, and keeps the answer.
// Gives back the answer, or `null` with the reason why there is none.
export async function askRouting($: EngineInterface, change?: string) {
  const at = await where($)
  const answer = parse(await run($, ['routing', ...(change === undefined ? [] : [change]), '--json', ...at.session]))

  if (isRouting(answer)) {
    const kept = tidy(answer)

    await keepRouting($, kept)

    return { answer: kept, trouble: '' }
  }

  if (isRecord(answer) && typeof answer.error === 'string') {
    await keepTrouble($, answer.error, labelOf(answer))
  } else {
    await keepTrouble($, NO_PYTHON)
  }

  return { answer: null, trouble: (await getRow($)).trouble }
}

// Asks for the board of this chat and keeps it, with the row's answer that comes in it.
// Gives back the router's interval for the next asking, in milliseconds; 0 when it named none.
export async function askLive($: EngineInterface) {
  const at = await where($)
  const answer = parse(await run($, ['live', '--json', ...at.session, ...at.transcript]))

  if (isRecord(answer) && isRouting(answer.routing) && isBoard(answer.board)) {
    await keepRouting($, tidy(answer.routing))
    await keepLive($, {
      ticker: isRecord(answer.ticker) ? (answer.ticker as Live['ticker']) : null,
      board: answer.board,
      refresh_ms: typeof answer.refresh_ms === 'number' ? answer.refresh_ms : 0,
      ...(typeof answer.line === 'string' ? { line: answer.line } : {}),
      ...(isPulse(answer.pulse) ? { pulse: answer.pulse } : {}),
      ...(isChips(answer.chips) ? { chips: answer.chips } : {}),
    })

    return typeof answer.refresh_ms === 'number' ? answer.refresh_ms : 0
  }

  await keepLive($, null)

  // No board came. A reason that carries the router's label says routing itself is broken, and goes to the row.
  // A reason without one is about the board alone: the plain question is asked, so the row keeps its switch.
  // With no reason, it is asked only where there is nothing to draw the row from.
  const reason = isRecord(answer) && typeof answer.error === 'string' ? answer.error : null
  const label = isRecord(answer) ? labelOf(answer) : ''

  if (reason !== null && label !== '') {
    await keepTrouble($, reason, label)
  } else if (reason !== null || (await getRow($)).answer === null) {
    await askRouting($)
  }

  return 0
}

// The explainer, as the command line prints it.
export async function explainText($: EngineInterface) {
  return inWords(await run($, ['routing', '--explain']))
}

// The board, as the command line prints it.
export async function liveText($: EngineInterface) {
  const at = await where($)

  return inWords(await run($, ['live', ...at.session, ...at.transcript]))
}

// How routing stands, as the command line prints it, after switching when `change` is given.
export async function routingText($: EngineInterface, change?: string) {
  return inWords(await run($, ['routing', ...(change === undefined ? [] : [change])]))
}
