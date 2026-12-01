// The live board under the row: the agents of this chat, the model picked for each, the tokens each used and
// the estimate the router made. Every word, mark, width and tone on it is the router's (`router.py live`).
// This file lays them out, and asks again: when an agent starts or ends, when a turn ends, and, only while
// the board is open, at the interval the router names.
import type { EngineInterface, RenderInput, Timer } from 'claude-code'

import type { BoardState, Column, Line, Tone } from '../types'
import { askLive } from './ask'
import { hide, isHidden, isOpen, isConfirming, show, startDelay } from './state'

const PART = 'live'
// The three tones the router uses, as theme colors. A tone it never named is drawn as the plain one.
const COLORS = { good: 'success', bad: 'error', plain: 'inactive' } as const

let timer: Timer | null = null // the next asking, while the board is open
let isAsking = false // a call is under way
let isAskedAgain = false // something happened during it: one more call follows
// Whether the board is open, as this copy of the module last set it; `null` until it has looked. A read of
// `$.state` in a hook that is still running answers as the state stood when that hook first read it, and a
// helper call's hook runs for minutes, so the timer is not decided from such a read.
let isShown: boolean | null = null

export const colorOf = (tone: Tone | undefined) => (tone === undefined ? COLORS.plain : (COLORS[tone] ?? COLORS.plain))

const stopTimer = () => {
  timer?.cancel()
  timer = null
}

// The board is not shown any more (it was closed, or the explainer took its place): no asking on a timer.
export const leaveBoard = () => {
  isShown = false
  stopTimer()
}

// Asks the router for the board once, however many callers ask while it answers, and then waits the router's
// interval before the next asking, but only while the board is open or the status line has a heartbeat to keep. Never throws.
export async function refresh($: EngineInterface) {
  if (isAsking) {
    isAskedAgain = true

    return
  }

  isAsking = true

  try {
    let ms = 0

    isShown ??= await isOpen($, PART)

    do {
      isAskedAgain = false
      ms = await askLive($)
    } while (isAskedAgain)

    stopTimer()

    if (ms && ((isShown && !(await isHidden($))) || (await isConfirming($)))) {
      timer = $.clock.after(ms, () => {
        timer = null
        void refresh($)
      })
    }
  } catch {
    // the board keeps what it had
  } finally {
    isAsking = false
  }
}

// A helper call has begun, and what it writes about itself is there a moment later: one asking follows after
// the delay the router gave. Never throws.
export async function refreshSoon($: EngineInterface) {
  try {
    const ms = await startDelay($)

    if (ms) {
      $.clock.after(ms, () => {
        void refresh($)
      })
    }
  } catch {
    // the asking when the call returns still follows
  }
}

export async function openBoard($: EngineInterface) {
  isShown = true
  await show($, PART)
  await refresh($)
}

export async function closeBoard($: EngineInterface) {
  leaveBoard()
  await hide($, PART)
}

export async function toggleBoard($: EngineInterface) {
  if (await isOpen($, PART)) {
    await closeBoard($)
  } else {
    await openBoard($)
  }
}

// Draws the board from the router's last answer: grey, with the router's sentence under it, when the call
// after that answer failed.
export async function drawBoard($: EngineInterface, e: RenderInput<'AbovePrompt'>, now: BoardState, stale: string) {
  const { Box, Text } = $.ui.resolve(e)
  const board = now.answer?.board
  const isGrey = now.isStale
  const said = isGrey && stale !== '' ? <Text dimColor>{stale}</Text> : null

  if (board === undefined) {
    return said
  }

  // The router marks the columns a narrow row leaves out, each with the width from which it is shown.
  const columns = board.columns.filter(one => one.min_columns === undefined || e.props.bodyColumns >= one.min_columns)
  // A long title or model name is cut at its column's end, so every row keeps to one line.
  const cell = (line: Line, column: Column) => {
    if (column.key === 'title') {
      return (
        <Text wrap="truncate-end" dimColor={isGrey}>
          {line.mark ? `${line.mark} ${line.title}` : line.title}
        </Text>
      )
    }

    if (column.key === 'model') {
      return (
        <Text wrap="truncate-end" dimColor>
          {line.model}
        </Text>
      )
    }

    if (column.key === 'tokens') {
      return <Text dimColor={isGrey}>{line.tokens}</Text>
    }

    // A figure is never cut short: one wider than its column takes a second row instead.
    return <Text color={isGrey ? COLORS.plain : colorOf(line.tone)}>{column.key === 'saved' ? line.saved : ''}</Text>
  }
  // A line with no words in it (the total, before any helper) takes no row.
  const hasWords = (line: Line) => Boolean(line.title || line.model || line.tokens || line.saved)
  const draw = (line: Line) => (
    <Box columnGap={1}>
      <Box columnGap={2}>
        {columns.map(column => (
          <Box width={column.width} justifyContent={column.align === 'end' ? 'flex-end' : 'flex-start'}>
            {cell(line, column)}
          </Box>
        ))}
      </Box>
      {line.arrow ? <Text color={isGrey ? COLORS.plain : colorOf(line.arrow_tone)}>{line.arrow}</Text> : null}
    </Box>
  )

  return (
    <Box flexDirection="column">
      {board.head || board.spark ? (
        <Box columnGap={3} flexWrap="wrap">
          {board.head ? <Text dimColor>{board.head}</Text> : null}
          {board.spark ? <Text dimColor>{board.spark}</Text> : null}
        </Box>
      ) : null}
      {board.empty ? <Text dimColor>{board.empty}</Text> : null}
      {board.rows.filter(hasWords).map(draw)}
      {board.more ? <Text dimColor>{board.more}</Text> : null}
      {board.total && hasWords(board.total) ? draw(board.total) : null}
      {board.note ? <Text dimColor>{board.note}</Text> : null}
      {said}
    </Box>
  )
}
