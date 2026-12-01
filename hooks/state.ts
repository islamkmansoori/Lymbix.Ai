// Everything the row and the board are drawn from is kept in `$.state`, and every read and write of it is in
// this one file. Claude Code's validator follows `$` across an import only into a function declaration, and it
// lets an atom be read and written only in the file that made it.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Timer } from 'claude-code'

import type { BoardState, Live, Routing, RowState } from '../types'

const NO_ROW: RowState = { answer: null, trouble: '', broken: '' }
const NO_BOARD: BoardState = { answer: null, isStale: false }

const row = atom({ plugin: 'lymbix-ai', key: 'row' } as const, NO_ROW, { shape: 'row-1' })
const board = atom({ plugin: 'lymbix-ai', key: 'board' } as const, NO_BOARD, { shape: 'board-1' })
const open = atom({ plugin: 'lymbix-ai', key: 'open' } as const, '')

// What is open, as this copy of the module last wrote it; `null` until it has. A read of `$.state` in a hook that
// is still running (an agent call's hook runs for minutes) answers as the state stood when that hook first read
// it, so every decision here takes this variable when it is set. Only `see`, which the drawing subscribes to,
// reads the atom.
let openNow: string | null = null

async function whatIsOpen($: EngineInterface) {
  return openNow ?? (await read($, open))
}

async function setOpen($: EngineInterface, next: (was: string) => string) {
  const value = next(await whatIsOpen($))

  openNow = value
  await update($, open, () => value)
}

const isSame = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

// All of it at once, for the drawing: each read here is what draws the row again after a write.
export async function see($: EngineInterface) {
  const [nowRow, nowBoard, nowOpen] = await Promise.all([read($, row), read($, board), read($, open)])

  return { row: nowRow, board: nowBoard, open: nowOpen }
}

export async function getRow($: EngineInterface) {
  return read($, row)
}

// The heartbeat of the status line. It lives in module variables, not in `$.state`: a read of `$.state` inside a
// hook that is still running answers as the state stood when that hook began, so the timer is never decided from one.
let pulseTimer: Timer | null = null // the beat, while the line is shown with frames to cycle
let frames: readonly string[] = [] // the line once per beat, as the router gave them
let frameMs = 0 // the length of one beat, in milliseconds
let frameLimit = 0 // how long the motion may go on without a new answer, in milliseconds; 0: no limit
let frameAt = 0 // which frame is shown
let beats = 0 // beats since the last good answer: counted, never timed with a wall clock
let steady = '' // the plain line, shown whenever the beat stops

function setStatus($: EngineInterface, text: string | undefined) {
  try {
    $.ui.status(text)
  } catch {
    // a surface without a status line: the row is still opened by its command
  }
}

const stopPulse = () => {
  pulseTimer?.cancel()
  pulseTimer = null
  frames = []
  frameAt = 0
}

// One beat: the next frame, or, when the router has not answered for as long as it allowed, the plain line.
// Never throws.
export async function beat($: EngineInterface) {
  try {
    beats += 1

    if (frames.length < 2 || (frameLimit > 0 && beats * frameMs > frameLimit)) {
      stopPulse()
      setStatus($, steady)

      return
    }

    frameAt = (frameAt + 1) % frames.length
    setStatus($, frames[frameAt])
  } catch {
    // the line stays as it was
  }
}

// Where the rules make the row one small status line (`band` is `line`), that line is shown while nothing is
// open, in the router's own words: the board's line when it has one (it carries the figure), else the switch's.
// With anything open the row itself is drawn, and the line is taken away. While the router's answer carries more
// than one frame of the line (a breathing dot, or a turning circle while an agent works), the frames are cycled on
// the clock; the motion stops, and the plain line stands, when the answer has none, the row opens or hides, the board is old, or no new answer comes
// within the time the router named. Never throws.
export async function showLine($: EngineInterface) {
  try {
    const [nowRow, nowBoard, nowOpen] = await Promise.all([read($, row), read($, board), whatIsOpen($)])
    const answer = nowRow.answer
    const isLine = answer !== null && answer.band === 'line' && nowOpen === ''
    const text = isLine ? ((nowBoard.isStale ? undefined : nowBoard.answer?.line) ?? answer.line) : undefined
    const pulse = isLine && !nowBoard.isStale ? nowBoard.answer?.pulse : undefined
    const next = pulse !== undefined && pulse.lines.length > 1 && pulse.ms > 0 ? pulse : undefined

    steady = text ?? ''

    if (next === undefined) {
      stopPulse()
      setStatus($, text)

      return
    }

    frameLimit = next.for_ms

    if (pulseTimer !== null && isSame(frames, next.lines) && frameMs === next.ms) {
      return
    }

    // New frames (idle to working and back) are shown at once and carry on from the same place; a new length of
    // beat starts the timer again, so the speed changes with them.
    const timerStays = pulseTimer !== null && frameMs === next.ms

    frames = next.lines
    frameMs = next.ms
    frameAt = frameAt % frames.length

    setStatus($, frames[frameAt])

    if (!timerStays) {
      pulseTimer?.cancel()
      pulseTimer = $.clock.every(next.ms, () => {
        void beat($)
      })
    }
  } catch {
    // the line stays as it was
  }
}

// The router answered. An answer equal to the one already kept is not written, so nothing is drawn again.
export async function keepRouting($: EngineInterface, answer: Routing) {
  const next: RowState = { answer, trouble: '', broken: answer.words.broken }

  if (!isSame(await read($, row), next)) {
    await update($, row, () => next)
  }

  await showLine($)
}

// There is no answer to draw the row from. Either the router could not be asked (`label` is left out, and
// `reason` is this module's one sentence), or it said why it cannot answer: its own label then leads its
// reason, the one it sent with it or, failing that, the last one it sent.
export async function keepTrouble($: EngineInterface, reason: string, label?: string) {
  const was = await read($, row)
  const broken = label === undefined ? was.broken : label || was.broken
  const trouble = label === undefined || broken === '' ? reason : `${broken} ${reason}`
  const next: RowState = { answer: null, trouble, broken }

  if (!isSame(was, next)) {
    await update($, row, () => next)
  }

  await showLine($)
}

// The board's new answer, or `null` when the call failed: the last board stays and is marked as old.
export async function keepLive($: EngineInterface, answer: Live | null) {
  const was = await read($, board)
  const next: BoardState = answer === null ? { answer: was.answer, isStale: true } : { answer, isStale: false }

  if (answer !== null) {
    beats = 0 // a good answer: the router is still confirming the work
  }

  if (!isSame(was, next)) {
    await update($, board, () => next)
  }

  await showLine($)
}

// How long after an agent call begins the board is asked for again; the number is the router's. 0: not at all.
export async function startDelay($: EngineInterface) {
  const ms = (await read($, row)).answer?.timing?.after_start_ms

  return typeof ms === 'number' ? ms : 0
}

// Whether the rules keep the row from being drawn (or there is no answer to draw it from): the test the drawing
// makes. Nothing under a row that is not drawn is asked for on a timer.
export async function isHidden($: EngineInterface) {
  const now = (await read($, row)).answer

  return (
    now === null ||
    now.band === 'never' ||
    (now.band === 'when_off' && now.on) ||
    (now.band === 'line' && (await whatIsOpen($)) === '')
  )
}

// Whether the status line is shown now with a motion the router must keep confirming (agents working): the rules
// make the row one line, nothing is open, and the router's last board answer carries more than one frame and a
// limit above 0. Only then is the router asked again on a timer with the board shut, so the motion ends when the
// work ends. The calm dot (no limit) never causes an asking.
export async function isConfirming($: EngineInterface) {
  const [nowRow, nowBoard, nowOpen] = await Promise.all([read($, row), read($, board), whatIsOpen($)])

  return (
    nowRow.answer?.band === 'line' &&
    nowOpen === '' &&
    !nowBoard.isStale &&
    (nowBoard.answer?.pulse?.lines.length ?? 0) > 1 &&
    (nowBoard.answer?.pulse?.for_ms ?? 0) > 0
  )
}

export async function isOpen($: EngineInterface, part: string) {
  return (await whatIsOpen($)) === part
}

// Opens one part under the row. The other one closes, so the row never holds both.
export async function show($: EngineInterface, part: string) {
  await setOpen($, () => part)
  await showLine($)
}

// Closes `part` if it is the one open, and leaves the other alone. Where the row is one status line while closed,
// the row itself stays open: only its Close button, or `/routing close`, takes it away.
export async function hide($: EngineInterface, part: string) {
  const rest = (await read($, row)).answer?.band === 'line' ? 'row' : ''

  await setOpen($, was => (was === part ? rest : was))
  await showLine($)
}

// Opens the row where it is one status line while closed; elsewhere it is always there and nothing changes.
export async function openRow($: EngineInterface) {
  if ((await read($, row)).answer?.band === 'line' && (await whatIsOpen($)) === '') {
    await show($, 'row')
  }
}

// Closes the row and whatever is open under it: where the rules say so, the one status line is back.
export async function shut($: EngineInterface) {
  await setOpen($, () => '')
  await showLine($)
}
