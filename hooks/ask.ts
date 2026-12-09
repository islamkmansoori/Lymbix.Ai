// Asks `scripts/router.py` and keeps what it answered. Two of its commands are run from here and no other:
// `routing` (is routing on in this folder, the row's words, the switch) and `live` (the board), and `currency`
// (the currency of the figures) when a person picks one, and `memory on|off` (the memory switch of the board).
// Nothing in this file decides or words anything, except the one sentence shown when no Python answers.
import type { EngineInterface } from 'claude-code'

import type { Activity, Board, Cold, Memory, Plan, Chips, Currency, Dash, Live, Pulse, Routing } from '../types'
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
let modelAsked = '' // the model the chat was set to when the board was last asked for ('' where the engine did not say)
let coldNow: Cold | null = null // the cold-chat block of the board's last answer; null: none came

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

// Whether `currency` of the routing answer is well formed: the words and numbers it is drawn from, and choices that
// each have a value and a label.
const isCurrency = (value: unknown): value is Currency =>
  isRecord(value) &&
  typeof value.value === 'string' &&
  typeof value.shown === 'string' &&
  typeof value.symbol === 'string' &&
  typeof value.rate === 'number' &&
  typeof value.as_of === 'string' &&
  typeof value.detected === 'string' &&
  typeof value.stale === 'boolean' &&
  typeof value.note === 'string' &&
  Array.isArray(value.choices) &&
  value.choices.every(one => isRecord(one) && typeof one.value === 'string' && typeof one.label === 'string')

const isCells = (value: unknown) => typeof value === 'number' && Number.isInteger(value) && value >= 0

// The widest a bar may be, in cells: the pieces of a bar that add up to more are not drawn.
const MOST_CELLS = 200

// Whether one bar of `dash` is well formed: a title, pieces of whole cells that add up to no more than the most,
// words (or none), and a key of shade and words.
const isBar = (value: unknown) =>
  isRecord(value) &&
  typeof value.title === 'string' &&
  (value.text === undefined || typeof value.text === 'string') &&
  Array.isArray(value.pieces) &&
  value.pieces.every(one => isRecord(one) && isCells(one.cells) && typeof one.shade === 'number') &&
  value.pieces.reduce((sum: number, one: { cells: number }) => sum + one.cells, 0) <= MOST_CELLS &&
  Array.isArray(value.key) &&
  value.key.every(one => isRecord(one) && typeof one.shade === 'number' && typeof one.text === 'string')

// Whether `dash` of the board is well formed: tiles with a figure and a label, two bars that may be null, a line.
const isDash = (value: unknown): value is Dash =>
  isRecord(value) &&
  Array.isArray(value.tiles) &&
  value.tiles.every(one => isRecord(one) && typeof one.value === 'string' && typeof one.label === 'string') &&
  (value.cost === null || isBar(value.cost)) &&
  (value.mix === null || isBar(value.mix)) &&
  (value.gap === undefined || typeof value.gap === 'string')

// Whether `cold` of the board's answer is well formed: whether to show the line, its words, and the two timings.
const isCold = (value: unknown): value is Cold =>
  isRecord(value) &&
  typeof value.show === 'boolean' &&
  typeof value.text === 'string' &&
  typeof value.check_ms === 'number' &&
  typeof value.cold_in_ms === 'number'

// Whether `memory` of the board is well formed: the words, the switch, the tiles and the bars the section is drawn from.
const isMemory = (value: unknown): value is Memory =>
  isRecord(value) &&
  (value.state === 'on' || value.state === 'off') &&
  typeof value.title === 'string' &&
  typeof value.status === 'string' &&
  typeof value.button === 'string' &&
  typeof value.back === 'string' &&
  typeof value.path === 'string' &&
  typeof value.path_text === 'string' &&
  isRecord(value.switch) &&
  (value.switch.to === 'on' || value.switch.to === 'off') &&
  typeof value.switch.label === 'string' &&
  typeof value.switch.command === 'string' &&
  Array.isArray(value.tiles) &&
  value.tiles.every(one => isRecord(one) && typeof one.value === 'string' && typeof one.label === 'string' && typeof one.note === 'string') &&
  Array.isArray(value.bars) &&
  value.bars.every(
    one =>
      isRecord(one) &&
      typeof one.label === 'string' &&
      typeof one.text === 'string' &&
      Array.isArray(one.pieces) &&
      one.pieces.every((piece: unknown) => isRecord(piece) && isCells(piece.cells) && typeof piece.shade === 'number') &&
      one.pieces.reduce((sum: number, piece: { cells: number }) => sum + piece.cells, 0) <= MOST_CELLS,
  ) &&
  Array.isArray(value.lines) &&
  value.lines.every(one => typeof one === 'string')

// `value` without the keys `names` that are not of the kind `isKind` accepts: each wrong field goes alone.
const withoutBad = <T extends Record<string, unknown>>(value: T, isKind: Record<string, (one: unknown) => boolean>): T => {
  const rest: Record<string, unknown> = { ...value }

  for (const [key, ok] of Object.entries(isKind)) {
    if (rest[key] !== undefined && !ok(rest[key])) {
      delete rest[key]
    }
  }

  return rest as T
}

const isText = (one: unknown) => typeof one === 'string'
const isToneName = (one: unknown) => one === 'good' || one === 'bad' || one === 'plain'

// One line of the board as it is kept: a `state`, `status` or `status_tone` of the wrong kind is left out alone.
const tidyLine = (line: unknown) =>
  isRecord(line) ? withoutBad(line, { state: isText, status: isText, status_tone: isToneName }) : line

// The board as it is kept: a `dash` that is not well formed is left out, a `totals` that is not text is left out,
// the new fields of a line that are not well formed are left out one by one, and the rest stays.
const tidyBoard = (board: Board): Board => {
  let kept = board

  if (kept.dash !== undefined && !isDash(kept.dash)) {
    const { dash: _left, ...rest } = kept

    kept = rest
  }

  if (kept.totals !== undefined && typeof kept.totals !== 'string') {
    const { totals: _left, ...rest } = kept

    kept = rest
  }

  if (kept.value !== undefined && typeof kept.value !== 'string') {
    const { value: _left, ...rest } = kept

    kept = rest
  }

  if (kept.memory !== undefined && !isMemory(kept.memory)) {
    const { memory: _left, ...rest } = kept

    kept = rest
  }

  return {
    ...kept,
    rows: kept.rows.map(tidyLine) as Board['rows'],
    ...(isRecord(kept.total) ? { total: tidyLine(kept.total) as Board['total'] } : {}),
  }
}

// Whether `about` of the routing answer is well formed: a list of points that each have a label and a text.
const isAbout = (value: unknown) =>
  Array.isArray(value) && value.every(one => isRecord(one) && typeof one.label === 'string' && typeof one.text === 'string')

// Whether `activity` is well formed: words and a tone.
const isActivity = (value: unknown): value is Activity =>
  isRecord(value) && typeof value.text === 'string' && isToneName(value.tone)

// Whether a figure is well formed: its words, its arrow and its two tones are what the row is drawn from.
const isFigure = (value: unknown) =>
  value === null ||
  (isRecord(value) &&
    typeof value.text === 'string' &&
    isToneName(value.tone) &&
    (value.arrow === undefined || typeof value.arrow === 'string') &&
    (value.arrow_tone === undefined || isToneName(value.arrow_tone)))

// Whether `plan` of the routing answer is well formed: the words and numbers the fee field is drawn from.
const isPlan = (value: unknown): value is Plan =>
  isRecord(value) &&
  ['name', 'name_from', 'currency', 'fee_text', 'label', 'placeholder', 'save', 'ask'].every(key => typeof value[key] === 'string') &&
  typeof value.fee === 'number' &&
  typeof value.cycle_day === 'number' &&
  typeof value.is_set === 'boolean'

// The figure as it is kept: a `detail` that is not a string is left out, and the rest stays.
const tidyTicker = (ticker: Live['ticker']): Live['ticker'] => {
  if (ticker === null || ticker.detail === undefined || typeof ticker.detail === 'string') {
    return ticker
  }

  const { detail: _left, ...rest } = ticker

  return rest
}

// The routing answer as it is kept: `chips`, `currency` or `about` that is not well formed is left out, and the rest stays.
const tidy = (answer: Routing): Routing => {
  let kept = answer

  if (kept.chips !== undefined && !isChips(kept.chips)) {
    const { chips: _left, ...rest } = kept

    kept = rest
  }

  if (kept.currency !== undefined && !isCurrency(kept.currency)) {
    const { currency: _left, ...rest } = kept

    kept = rest
  }

  if (kept.about !== undefined && !isAbout(kept.about)) {
    const { about: _left, ...rest } = kept

    kept = rest
  } else if (kept.about !== undefined) {
    // a point's `icon` that is not text is left out alone
    kept = { ...kept, about: kept.about.map(one => withoutBad(one, { icon: isText })) }
  }

  // The `row` form's fields: each one that is not well formed is left out alone.
  if (kept.activity !== undefined && !isActivity(kept.activity)) {
    const { activity: _left, ...rest } = kept

    kept = rest
  }

  if (kept.figure !== undefined && !isFigure(kept.figure)) {
    const { figure: _left, ...rest } = kept

    kept = rest
  } else if (kept.figure) {
    kept = { ...kept, figure: tidyTicker(kept.figure) }
  }

  if (kept.plan !== undefined && !isPlan(kept.plan)) {
    const { plan: _left, ...rest } = kept

    kept = rest
  }

  if (kept.words.report !== undefined && typeof kept.words.report !== 'string') {
    const { report: _left, ...words } = kept.words

    kept = { ...kept, words }
  }

  if (kept.about_note !== undefined && typeof kept.about_note !== 'string') {
    const { about_note: _left, ...rest } = kept

    kept = rest
  }

  return kept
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

// The session, its transcript file and the model the chat is set to, asked for each time: a cleared chat is another
// session, and the model can be changed at any time. Every asking reads all three, so calls keep the order they began in.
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

  const model = await chatModel($)

  return {
    session: session === '' ? [] : ['--session', session],
    transcript: transcript === '' ? [] : ['--transcript', transcript],
    model,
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

// Asks the router to show the figures in another currency (`auto` or an ISO code). Gives back what it said and why
// it could not, as its own words; with no answer, this module's one sentence as the problem.
export async function askCurrency($: EngineInterface, value: string) {
  const answer = parse(await run($, ['currency', value, '--json']))

  if (isRecord(answer) && typeof answer.ok === 'boolean') {
    return {
      ok: answer.ok,
      said: typeof answer.said === 'string' ? answer.said : '',
      problem: typeof answer.problem === 'string' ? answer.problem : '',
    }
  }

  return { ok: false, said: '', problem: NO_PYTHON }
}

// The answer of a command that only says whether it worked: what it said, why it did not, in the router's words.
const verdict = (answer: unknown) =>
  isRecord(answer) && typeof answer.ok === 'boolean'
    ? {
        ok: answer.ok,
        said: typeof answer.said === 'string' ? answer.said : '',
        problem: typeof answer.problem === 'string' ? answer.problem : '',
      }
    : { ok: false, said: '', problem: NO_PYTHON }

// Asks the router to keep the plan's monthly fee, as the person typed it.
export async function askPlan($: EngineInterface, fee: string) {
  return verdict(parse(await run($, ['plan', fee, '--json'])))
}

// Asks the router to turn memory on or off in this folder (`memory on`, `memory off`, for this person alone). Gives back
// what it said, in its own words, and why it could not.
export async function askMemory($: EngineInterface, to: 'on' | 'off') {
  const answer = parse(await run($, ['memory', to, '--json']))

  if (isRecord(answer) && typeof answer.ok === 'boolean' && Array.isArray(answer.lines)) {
    const said = answer.lines.filter((one: unknown) => typeof one === 'string').join(' ')

    return { ok: answer.ok, said: answer.ok ? said : '', problem: answer.ok ? '' : said }
  }

  return { ok: false, said: '', problem: NO_PYTHON }
}

// The plan's own usage windows as the engine has them, as arguments for the router: the percentages are the
// engine's facts, handed on as they are. A missing op, an error or an empty list gives none.
async function windows($: EngineInterface) {
  const args: string[] = []

  try {
    const limits = (await $.session.usage()).rateLimits

    for (const [kind, used, resets] of [
      ['seven_day', '--week-used', '--week-resets'],
      ['five_hour', '--five-hour-used', '--five-hour-resets'],
    ] as const) {
      const one = Array.isArray(limits) ? limits.find(item => isRecord(item) && item.kind === kind) : undefined

      if (one !== undefined && typeof one.percentUsed === 'number') {
        args.push(used, String(one.percentUsed))

        if (typeof one.resetsAt === 'string' && one.resetsAt !== '') {
          args.push(resets, one.resetsAt)
        }
      }
    }
  } catch {
    // no windows: the router writes the report without them
  }

  return args
}

// Asks the router to write the person's report page and open it, with the plan's windows where the engine has them.
export async function askValue($: EngineInterface) {
  return verdict(parse(await run($, ['value', '--html', '--open', '--json', ...(await windows($))])))
}

// The model the chat is set to now, as the engine says it (it follows the model picker and /model at once, before the
// next prompt); '' where it cannot say. Asking it runs no program.
export async function chatModel($: EngineInterface) {
  try {
    const model = await $.session.model()

    return typeof model === 'string' ? model.trim() : ''
  } catch {
    return ''
  }
}

// The model the board was last asked for with, and the cold-chat block of its last answer (null: none came).
export const lastModelAsked = () => modelAsked
export const lastCold = () => coldNow

// Asks for the board of this chat and keeps it, with the row's answer that comes in it. The model the chat is set to
// goes with it, so the router can say when it was changed in a warm chat.
// Gives back the router's interval for the next asking, in milliseconds; 0 when it named none.
export async function askLive($: EngineInterface) {
  const at = await where($)

  modelAsked = at.model

  const answer = parse(
    await run($, ['live', '--json', ...at.session, ...at.transcript, ...(at.model === '' ? [] : ['--chat-model', at.model])]),
  )

  coldNow = isRecord(answer) && isCold(answer.cold) ? answer.cold : null

  if (isRecord(answer) && isRouting(answer.routing) && isBoard(answer.board)) {
    await keepRouting($, tidy(answer.routing))
    await keepLive($, {
      ticker: isRecord(answer.ticker) ? tidyTicker(answer.ticker as Live['ticker']) : null,
      board: tidyBoard(answer.board),
      refresh_ms: typeof answer.refresh_ms === 'number' ? answer.refresh_ms : 0,
      ...(typeof answer.line === 'string' ? { line: answer.line } : {}),
      ...(isPulse(answer.pulse) ? { pulse: answer.pulse } : {}),
      ...(isChips(answer.chips) ? { chips: answer.chips } : {}),
      ...(isActivity(answer.activity) ? { activity: answer.activity } : {}),
      ...(coldNow === null ? {} : { cold: coldNow }),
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
