// Everything the row and the board are drawn from is kept in `$.state`, and every read and write of it is in
// this one file. Claude Code's validator follows `$` across an import only into a function declaration, and it
// lets an atom be read and written only in the file that made it.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Timer } from 'claude-code'

import type { BoardState, Chips, Live, Routing, RowState } from '../types'

const NO_ROW: RowState = { answer: null, trouble: '', broken: '' }
const NO_BOARD: BoardState = { answer: null, isStale: false }

const row = atom({ plugin: 'lymbix-ai', key: 'row' } as const, NO_ROW, { shape: 'row-1' })
const board = atom({ plugin: 'lymbix-ai', key: 'board' } as const, NO_BOARD, { shape: 'board-1' })
const open = atom({ plugin: 'lymbix-ai', key: 'open' } as const, '')
// Which step of the small row's motion is drawn: an index into `chips.frames`, or -1 for the steady marks.
const step = atom({ plugin: 'lymbix-ai', key: 'beat' } as const, -1)
// The `row` form: whether the switch's choices are open in the row, and whether the row is folded away.
const choosing = atom({ plugin: 'lymbix-ai', key: 'choosing' } as const, false)
const folded = atom({ plugin: 'lymbix-ai', key: 'folded' } as const, false)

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

// The two flags of the `row` form, as this copy of the module last wrote them (`null` until it has). A value that has
// not changed is never written: every write of a value the row read draws the row again.
let choosingNow: boolean | null = null
let foldedNow: boolean | null = null

async function setChoosing($: EngineInterface, value: boolean) {
  if ((choosingNow ?? (await read($, choosing))) !== value) {
    await update($, choosing, () => value)
  }

  choosingNow = value
}

async function setFolded($: EngineInterface, value: boolean) {
  if ((foldedNow ?? (await read($, folded))) !== value) {
    await update($, folded, () => value)
  }

  foldedNow = value
}

const isSame = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

// All of it at once, for the drawing: each read here is what draws the row again after a write.
export async function see($: EngineInterface) {
  const [nowRow, nowBoard, nowOpen, nowStep, nowChoosing, nowFolded] = await Promise.all([
    read($, row),
    read($, board),
    read($, open),
    read($, step),
    read($, choosing),
    read($, folded),
  ])

  return { row: nowRow, board: nowBoard, open: nowOpen, beat: nowStep, choosing: nowChoosing, folded: nowFolded }
}

export async function getRow($: EngineInterface) {
  return read($, row)
}

// The heartbeat of the status line and of the small row's marks. It lives in module variables, not in `$.state`: a read of `$.state` inside a
// hook that is still running answers as the state stood when that hook began, so the timer is never decided from one.
let pulseTimer: Timer | null = null // the beat, while the line is shown with frames to cycle
let frames: readonly string[] = [] // the line once per beat, as the router gave them
let frameMs = 0 // the length of one beat, in milliseconds
let frameLimit = 0 // how long the motion may go on without a new answer, in milliseconds; 0: no limit
let frameAt = 0 // which frame is shown
let beats = 0 // beats since the last good answer: counted, never timed with a wall clock
let steady = '' // the plain line, shown whenever the beat stops
// The small row (`band` is `compact`) moves the same way, but a beat writes a step number instead of a status text.
let chipFrames: readonly (readonly string[])[] = [] // the two marks once per beat, as the router gave them
let isCompactBeat = false // the beat in motion is the small row's
// The step last written to the `beat` atom, as this copy of the module wrote it. A value that has not changed is
// never written: every write of a value the row read draws the row again.
let stepNow = -1

async function writeStep($: EngineInterface, value: number) {
  if (value !== stepNow) {
    stepNow = value
    await update($, step, () => value)
  }
}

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
  chipFrames = []
  isCompactBeat = false
  frameAt = 0
}

// One beat: the next frame, or, when the router has not answered for as long as it allowed, the plain line.
// Never throws.
export async function beat($: EngineInterface) {
  try {
    beats += 1

    const count = isCompactBeat ? chipFrames.length : frames.length

    if (count < 2 || (frameLimit > 0 && beats * frameMs > frameLimit)) {
      const wasCompact = isCompactBeat

      stopPulse()

      if (wasCompact) {
        await writeStep($, -1)
      } else {
        setStatus($, steady)
      }

      return
    }

    frameAt = (frameAt + 1) % count

    if (isCompactBeat) {
      await writeStep($, frameAt)
    } else {
      setStatus($, frames[frameAt])
    }
  } catch {
    // the line stays as it was
  }
}

// Where the rules make the row one small status line (`band` is `line`), that line is shown while nothing is
// open, in the router's own words: the board's line when it has one (it carries the figure), else the switch's.
// Where they make it two small buttons (`band` is `compact`), no status line is set; the buttons are drawn, and
// the motion of their marks is a step number kept in `$.state`. With anything open the row itself is drawn, and the
// line is taken away. While the router's answer carries more than one frame (a breathing dot, or a turning circle
// while an agent works), the frames are cycled on the clock; the motion stops, and the plain line (or the steady
// marks) stands, when the answer has none, the row opens or hides, the board is old, or no new answer comes
// within the time the router named. Never throws.
export async function showLine($: EngineInterface) {
  try {
    const [nowRow, nowBoard, nowOpen] = await Promise.all([read($, row), read($, board), whatIsOpen($)])
    const answer = nowRow.answer
    const isLine = answer !== null && answer.band === 'line' && nowOpen === ''
    const isCompact = answer !== null && answer.band === 'compact' && nowOpen === ''
    const text = isLine ? ((nowBoard.isStale ? undefined : nowBoard.answer?.line) ?? answer.line) : undefined
    const chips: Chips | undefined = isCompact
      ? ((nowBoard.isStale ? undefined : nowBoard.answer?.chips) ?? answer.chips)
      : undefined
    const pulse = isLine && !nowBoard.isStale ? nowBoard.answer?.pulse : undefined
    const moving = isCompact
      ? chips !== undefined && !nowBoard.isStale && chips.frames.length > 1 && chips.ms > 0
        ? { ms: chips.ms, for_ms: chips.for_ms }
        : undefined
      : pulse !== undefined && pulse.lines.length > 1 && pulse.ms > 0
        ? { ms: pulse.ms, for_ms: pulse.for_ms }
        : undefined
    const nextFrames = isCompact ? chips?.frames : pulse?.lines

    steady = text ?? ''

    if (moving === undefined || nextFrames === undefined) {
      stopPulse()

      setStatus($, text) // `undefined` in the small row's form: it sets no status text
      await writeStep($, -1)

      return
    }

    frameLimit = moving.for_ms

    const isSameMotion = pulseTimer !== null && isCompactBeat === isCompact && frameMs === moving.ms

    if (isSameMotion && isSame(isCompact ? chipFrames : frames, nextFrames)) {
      return
    }

    // New frames (idle to working and back) are shown at once and carry on from the same place; a new length of
    // beat starts the timer again, so the speed changes with them.
    const timerStays = isSameMotion
    const place = isCompactBeat === isCompact ? frameAt : 0

    frames = []
    chipFrames = []

    if (isCompact) {
      chipFrames = chips?.frames ?? []
    } else {
      frames = pulse?.lines ?? []
    }

    isCompactBeat = isCompact
    frameMs = moving.ms
    frameAt = place % nextFrames.length

    if (isCompact) {
      setStatus($, undefined)
      await writeStep($, frameAt)
    } else {
      setStatus($, frames[frameAt])
      await writeStep($, -1)
    }

    if (!timerStays) {
      pulseTimer?.cancel()
      pulseTimer = $.clock.every(moving.ms, () => {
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

// Whether the row is shown now with a motion the router must keep confirming (agents working): the rules make the
// row one line or two small buttons, nothing is open, and the router's last board answer carries more than one
// frame and a limit above 0. Only then is the router asked again on a timer with the board shut, so the motion ends when the
// work ends. The calm dot (no limit) never causes an asking.
export async function isConfirming($: EngineInterface) {
  const [nowRow, nowBoard, nowOpen] = await Promise.all([read($, row), read($, board), whatIsOpen($)])

  if (nowRow.answer?.band === 'compact') {
    return (
      nowOpen === '' &&
      !nowBoard.isStale &&
      (nowBoard.answer?.chips?.frames.length ?? 0) > 1 &&
      (nowBoard.answer?.chips?.for_ms ?? 0) > 0
    )
  }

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
  await setChoosing($, false)
  await setFolded($, false)
  await showLine($)
}

// Closes `part` if it is the one open, and leaves the other alone. Where the row is one status line or two small
// buttons while closed, the row itself stays open: only its Close button, or `/routing close`, takes it away.
export async function hide($: EngineInterface, part: string) {
  const band = (await read($, row)).answer?.band
  const rest = band === 'line' || band === 'compact' ? 'row' : ''

  await setOpen($, was => (was === part ? rest : was))
  await showLine($)
}

// Opens the row where it is one status line or two small buttons while closed; elsewhere it is always there and
// nothing changes.
export async function openRow($: EngineInterface) {
  const band = (await read($, row)).answer?.band

  if (band === 'row') {
    await setFolded($, false)
  }

  if ((band === 'line' || band === 'compact') && (await whatIsOpen($)) === '') {
    await show($, 'row')
  }
}

// Closes the row and whatever is open under it: where the rules say so, the one status line or the small row is back.
export async function shut($: EngineInterface) {
  await setOpen($, () => '')
  await showLine($)
}

// The `row` form: the switch's choices open in the row, or close again.
export async function toggleChoices($: EngineInterface) {
  await setChoosing($, !(choosingNow ?? (await read($, choosing))))
}

export async function closeChoices($: EngineInterface) {
  await setChoosing($, false)
}

// The `row` form's one close control: with the choices open it closes them; with a drawer open it closes that;
// with nothing open it folds the row away. Says which of the three it did.
export async function closeBand($: EngineInterface) {
  if (choosingNow ?? (await read($, choosing))) {
    await setChoosing($, false)

    return 'choices'
  }

  if ((await whatIsOpen($)) !== '') {
    await setOpen($, () => '')
    await showLine($)

    return 'drawer'
  }

  await setFolded($, true)

  return 'row'
}
