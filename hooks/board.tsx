// The live board under the row: the agents of this chat, the model picked for each, the tokens each used and
// the estimate the router made. Every word, mark, width and tone on it is the router's (`router.py live`).
// This file lays them out, and asks again: when an agent starts or ends, when a turn ends, and, only while
// the board is open, at the interval the router names.
import type { EngineInterface, RenderInput, Timer } from 'claude-code'

import type { Bar, BoardState, Column, Line, Memory, Tile, Tone } from '../types'
import { askLive, askMemory, askValue, chatModel, lastCold, lastModelAsked } from './ask'
import { bar as barSvg, headline, headlineWidth, icon, svgOf } from './art'
import { hide, isHidden, isOpen, isConfirming, show, startDelay } from './state'

const PART = 'live'
const MEMORY_PART = 'memory'

// ---- Presentation only: colours and sizes. The router decides what a shade, a tone or a cell means; this block
// ---- only says what it looks like. Hex is always six digits (the terminal surface takes no alpha).
// The three tones the router uses, as theme colors. A tone it never named is drawn as the plain one.
const COLORS = { good: 'success', bad: 'error', plain: 'inactive' } as const
// The shades of a bar's pieces, as the router numbers them: 0 what was spent, 1 to 4 the four model colours, 5 a
// saving, 6 a cost above the baseline. A shade the router numbers in a way this list does not know is shade 0.
const SHADES = ['#8a8a8a', '#4ec9b0', '#4d9de0', '#d97757', '#b392f0', '#89d185', '#f14c4c'] as const
// A filled, rounded, line-less shape like Claude's own "agents" bubble (a neutral grey at 18%, no visible border
// line, and the exact green of Claude's own dot). The row's small buttons and the board's tiles share them.
export const BUBBLE = '#8080802e'
export const NO_LINE = '#00000000'
export const GOOD = '#89d185'
// The cell the title of a bar takes beside it, the narrowest row that still lays a bar beside its title, and the
// gaps between the parts.
const TITLE_CELLS = 9
const SIDE_MIN_COLUMNS = 60
const TILE_GAP = 1.5
const KEY_GAP = 2
// ----

let timer: Timer | null = null // the next asking, while the board is open
let isAsking = false // a call is under way
let isAskedAgain = false // something happened during it: one more call follows
// Whether the board is open, as this copy of the module last set it; `null` until it has looked. A read of
// `$.state` in a hook that is still running answers as the state stood when that hook first read it, and a
// agent call's hook runs for minutes, so the timer is not decided from such a read.
let isShown: boolean | null = null

export const colorOf = (tone: Tone | undefined) => (tone === undefined ? COLORS.plain : (COLORS[tone] ?? COLORS.plain))

export const shadeColor = (shade: number) => SHADES[shade] ?? SHADES[0]

// The report button was pressed and the router has not answered yet: a second press does nothing.
let isReporting = false

// Asks the router to write and open the person's report, and shows what it said (or why it could not).
async function pressReport($: EngineInterface) {
  if (isReporting) {
    return
  }

  isReporting = true

  try {
    const asked = await askValue($)
    const text = asked.problem || asked.said

    if (text) {
      $.ui.toast(text)
    }
  } finally {
    isReporting = false
  }
}

const stopTimer = () => {
  timer?.cancel()
  timer = null
}

// The board is not shown any more (it was closed, or the explainer took its place): no asking on a timer.
export const leaveBoard = () => {
  isShown = false
  stopTimer()
}

// ---- The cold-chat check. While the router sends a cold-chat block, the row looks once per its `check_ms`: it reads
// ---- the clock and the model the chat is set to (no program is run, no model is asked), and asks the router again
// ---- only when the time the router named has come (the chat would now be called cold) or the model was changed.
let coldTimer: Timer | null = null
let coldEvery = 0 // the interval the timer runs at, in milliseconds
let coldDue = 0 // the clock time from which the router would call the chat cold; 0: no such time
let isColdLooking = false

async function lookCold($: EngineInterface) {
  if (isColdLooking) {
    return
  }

  isColdLooking = true

  try {
    const now = await $.clock.now()
    const model = await chatModel($)

    if ((coldDue > 0 && now >= coldDue) || (model !== '' && model !== lastModelAsked())) {
      coldDue = 0
      await refresh($)
    }
  } catch {
    // the next look tries again
  } finally {
    isColdLooking = false
  }
}

// After each asking: the check follows the router's last block; without one (the line is off, the router is older, or
// the call failed) there is no check until the next answer brings one.
async function keepColdCheck($: EngineInterface) {
  const cold = lastCold()

  if (cold === null || cold.check_ms <= 0) {
    coldTimer?.cancel()
    coldTimer = null
    coldEvery = 0
    coldDue = 0

    return
  }

  coldDue = cold.cold_in_ms > 0 ? (await $.clock.now()) + cold.cold_in_ms : 0

  if (coldTimer === null || coldEvery !== cold.check_ms) {
    coldTimer?.cancel()
    coldEvery = cold.check_ms
    coldTimer = $.clock.every(cold.check_ms, () => {
      void lookCold($)
    })
  }
}

// Asks the router for the board once, however many callers ask while it answers, and then waits the router's
// interval before the next asking, but only while the board is open or the row has a heartbeat to keep. Never throws.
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

    await keepColdCheck($)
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

// An agent call has begun, and what it writes about itself is there a moment later: one asking follows after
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

// The Memory drawer: it takes the Live drawer's place (the row never holds both), so the board's asking stops; the
// figures are the ones of the last answer, and one more asking follows so that they are fresh.
export async function openMemory($: EngineInterface) {
  leaveBoard()
  await show($, MEMORY_PART)
  await refresh($)
}

// The memory switch was pressed: the router turns memory on or off for this folder, says what it did, and the
// section is drawn again from a new answer.
async function pressMemory($: EngineInterface, to: 'on' | 'off') {
  const asked = await askMemory($, to)
  const text = asked.problem || asked.said

  if (text) {
    $.ui.toast(text)
  }

  await refresh($)
}

// Draws the Memory section from the router's last answer (`board.memory`): its name and state, the switch, three
// tiles, the two bars that set the whole saved conversation beside the piece put back (on one scale, with their
// sizes in words), and the router's sentences. `null` where the router sent none. Every word and figure is the
// router's; the bars' cells are its too.
export function drawMemory($: EngineInterface, e: RenderInput<'AbovePrompt'>, now: BoardState, backLabel?: string) {
  const table = $.ui.resolve(e)
  const { Box, Button, Text } = table
  const Svg = svgOf(table, e.surface)
  const memory: Memory | undefined = now.answer?.board.memory
  const isGrey = now.isStale

  if (memory === undefined) {
    return null
  }

  const barWidth = 160
  const barHeight = 8
  // The terminal draws the same two bars in few cells: the router's cells, scaled down to this many.
  const termCells = 24
  // Shade 0 and 1 as the board numbers them; 7 is the empty rest of a bar: the panel's own faint grey.
  const colorOfPiece = (shade: number) => (shade === 7 ? BUBBLE : shadeColor(isGrey ? 0 : shade))
  const picture = (bar: Memory['bars'][number]) => (Svg === undefined ? '' : barSvg(bar.pieces, colorOfPiece, barWidth, barHeight))
  const cellsOf = (cells: number) => (cells > 0 ? Math.max(1, Math.round((cells * termCells) / 100)) : 0)
  // A bar: its name and size in words on a line of their own (they wrap, never cut), the bar under it, so that the
  // pair keeps to the room of a narrow panel (360 px and up).
  const row = (bar: Memory['bars'][number]) => (
    <Box flexDirection="column" rowGap={0.1}>
      <Box columnGap={1} flexWrap="wrap">
        <Text dimColor>{bar.label}</Text>
        <Text dimColor>{bar.text}</Text>
      </Box>
      {Svg !== undefined && picture(bar) !== '' ? (
        <Svg source={picture(bar)} alt={`${bar.label}: ${bar.text}`} width={barWidth} height={barHeight} />
      ) : (
        <Box>
          {bar.pieces.map(piece =>
            piece.shade === 7 ? (
              <Text dimColor>{'·'.repeat(cellsOf(piece.cells))}</Text>
            ) : (
              <Text backgroundColor={shadeColor(isGrey ? 0 : piece.shade)}>{' '.repeat(cellsOf(piece.cells))}</Text>
            ),
          )}
        </Box>
      )}
    </Box>
  )
  // A tile: the figure and what it counts on one line, and the router's note under them (the note wraps onto more
  // lines where the room is short; it is never cut).
  const tile = (one: Memory['tiles'][number]) => (
    <Box
      key={one.key}
      flexDirection="column"
      flexGrow={1}
      width={12}
      minWidth={10}
      paddingTop={0.1}
      paddingBottom={0.1}
      paddingLeft={1}
      paddingRight={1}
      borderStyle="round"
      borderColor="#80808040"
      backgroundColor="background"
    >
      <Box columnGap={1} alignItems="center" flexWrap="nowrap">
        {Svg !== undefined && e.surface === 'vscode' ? (
          <Svg source={headline(one.value, 'plain', 15, 20)} alt={one.value} width={headlineWidth(one.value, 15)} height={20} />
        ) : (
          <Text bold dimColor={isGrey}>
            {one.value}
          </Text>
        )}
        <Text dimColor>{one.label}</Text>
      </Box>
      <Text dimColor>{one.note}</Text>
    </Box>
  )

  return (
    <Box flexDirection="column">
      <Box justifyContent="space-between" alignItems="center" flexWrap="wrap" columnGap={1}>
        <Box columnGap={1} alignItems="center">
          <Text bold>{memory.title}</Text>
          <Text dimColor>{'·'}</Text>
          <Text dimColor>{memory.status}</Text>
        </Box>
        <Box columnGap={1} alignItems="center">
          <Button key="memory-switch" plain dimColor onPress={() => pressMemory($, memory.switch.to)}>
            {memory.switch.label}
          </Button>
          {backLabel === undefined || backLabel === '' ? null : (
            <Button key="memory-back" plain dimColor onPress={() => openBoard($)}>
              {backLabel}
            </Button>
          )}
        </Box>
      </Box>
      <Box columnGap={1} flexWrap="nowrap">
        {memory.tiles.map(tile)}
      </Box>
      {memory.bars.map(row)}
      {memory.lines.length === 0 ? null : <Text dimColor>{memory.lines.join(' ')}</Text>}
      {memory.path_text === '' ? null : <Text dimColor>{memory.path_text}</Text>}
    </Box>
  )
}

// Draws the board from the router's last answer: grey, with the router's sentence under it, when the call
// after that answer failed.
export async function drawBoard($: EngineInterface, e: RenderInput<'AbovePrompt'>, now: BoardState, stale: string, isRowForm = false, reportLabel?: string) {
  const table = $.ui.resolve(e)
  const { Box, Button, Text } = table
  const Svg = svgOf(table, e.surface)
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
      const picture = Svg === undefined || line.state === undefined ? '' : icon(line.state)

      // Where the router names a state and the surface can draw a picture, the picture takes the text mark's place.
      if (Svg !== undefined && picture !== '') {
        return (
          <Box columnGap={1}>
            <Svg source={picture} alt={line.state ?? ''} width={14} height={14} />
            <Text wrap="truncate-end" dimColor={isGrey}>
              {line.title}
            </Text>
          </Box>
        )
      }

      return (
        <Text wrap="truncate-end" dimColor={isGrey}>
          {line.mark ? `${line.mark} ${line.title}` : line.title}
        </Text>
      )
    }

    if (column.key === 'status') {
      const tone = line.status_tone

      return isGrey || tone === undefined || tone === 'plain' ? (
        <Text dimColor>{line.status ?? ''}</Text>
      ) : (
        <Text color={colorOf(tone)}>{line.status ?? ''}</Text>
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
  // A line with no words in it (the total, before any agent) takes no row.
  const hasWords = (line: Line) => Boolean(line.title || line.model || line.tokens || line.saved || line.status)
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

  const { dash } = board
  const hasTotals = typeof board.totals === 'string' && board.totals !== ''
  const value = typeof board.value === 'string' && board.value !== '' ? board.value : ''
  const hasReport = typeof reportLabel === 'string' && reportLabel !== ''
  // The button to the Memory drawer, on the head line (where it is seen without scrolling), where the router sent a Memory
  // section (the row form only).
  const memoryButton = isRowForm ? board.memory?.button : undefined
  const hasMemory = typeof memoryButton === 'string' && memoryButton !== ''
  // A tile: a filled rounded block, the figure (with its arrow) over what it is.
  const tile = (one: Tile) =>
    isRowForm ? rowTile(one) : (
    <Box
      flexDirection="column"
      paddingLeft={1}
      paddingRight={1}
      borderStyle="round"
      borderColor={NO_LINE}
      backgroundColor={BUBBLE}
    >
      <Box columnGap={1}>
        <Text bold dimColor={isGrey} color={isGrey ? COLORS.plain : colorOf(one.tone)}>
          {one.value}
        </Text>
        {one.arrow ? (
          <Text dimColor={isGrey} color={isGrey ? COLORS.plain : colorOf(one.arrow_tone)}>
            {one.arrow}
          </Text>
        ) : null}
      </Box>
      <Text dimColor>{one.label}</Text>
    </Box>
    )
  // A tile of the `row` form: the same words, in a card of equal width with a thin grey line. On VS Code the figure
  // is a picture (its words and arrow are its `alt`); elsewhere it is bold text as in every form.
  const rowTile = (one: Tile) => {
    const tone = isGrey ? 'plain' : one.tone
    const words = one.arrow ? `${one.value} ${one.arrow}` : one.value

    return (
      <Box
        flexDirection="column"
        flexGrow={1}
        width={12}
        minWidth={10}
        paddingTop={0.1}
        paddingBottom={0.1}
        paddingLeft={1}
        paddingRight={1}
        borderStyle="round"
        borderColor="#80808040"
        backgroundColor="background"
      >
        {Svg !== undefined && e.surface === 'vscode' ? (
          <Svg source={headline(words, tone, 15, 20)} alt={words} width={headlineWidth(words, 15)} height={20} />
        ) : (
          <Box columnGap={1}>
            <Text bold dimColor={isGrey} color={isGrey ? COLORS.plain : colorOf(one.tone)}>
              {one.value}
            </Text>
            {one.arrow ? (
              <Text dimColor={isGrey} color={isGrey ? COLORS.plain : colorOf(one.arrow_tone)}>
                {one.arrow}
              </Text>
            ) : null}
          </Box>
        )}
        <Text dimColor>{one.label}</Text>
      </Box>
    )
  }
  // The pieces of a bar side by side, one colored run of blanks each, with the router's cell counts.
  const barWidth = isRowForm ? 160 : 220
  const barHeight = isRowForm ? 8 : 10
  const pieces = (bar: Bar) => {
    // Where the surface has a picture element: one rounded bar as a picture, with the same cells and shades.
    const picture = Svg === undefined ? '' : barSvg(bar.pieces, shade => shadeColor(isGrey ? 0 : shade), barWidth, barHeight)

    if (Svg !== undefined && picture !== '') {
      return <Svg source={picture} alt={[bar.title, bar.text || bar.key.map(one => one.text).join(', ')].filter(Boolean).join(': ')} width={barWidth} height={barHeight} />
    }

    return (
    <Box>
      {bar.pieces.map(piece => (
        <Text backgroundColor={shadeColor(isGrey ? 0 : piece.shade)}>{' '.repeat(piece.cells)}</Text>
      ))}
    </Box>
    )
  }
  // A bar's title, the bar and its words: on one line, or (a narrow row) the bar under its title.
  const isWide = e.props.bodyColumns >= SIDE_MIN_COLUMNS
  // The `row` form: each bar is one row (a title of fixed width, the bar, then its words or else its key), wrapping
  // only where the panel is too narrow.
  const rowBar = (one: Bar) => (
    <Box columnGap={1} alignItems="center" flexWrap="wrap">
      <Box width={5}>
        <Text dimColor wrap="truncate-end">
          {one.title}
        </Text>
      </Box>
      {pieces(one)}
      {one.text ? (
        <Text dimColor>{one.text}</Text>
      ) : (
        one.key.map(item => (
          <Box columnGap={1}>
            <Text color={shadeColor(isGrey ? 0 : item.shade)}>■</Text>
            <Text dimColor>{item.text}</Text>
          </Box>
        ))
      )}
    </Box>
  )
  const bar = (one: Bar) => isRowForm ? rowBar(one) : (
    <Box flexDirection="column">
      <Box columnGap={1} flexDirection={isWide ? 'row' : 'column'}>
        <Box width={isWide ? TITLE_CELLS : undefined}>
          <Text dimColor wrap="truncate-end">
            {one.title}
          </Text>
        </Box>
        {isWide ? (
          pieces(one)
        ) : (
          <Box columnGap={1}>
            {pieces(one)}
            {one.text ? <Text dimColor>{one.text}</Text> : null}
          </Box>
        )}
        {isWide && one.text ? <Text dimColor>{one.text}</Text> : null}
      </Box>
      {one.key.length > 0 ? (
        <Box columnGap={KEY_GAP} flexWrap="wrap" paddingLeft={isWide ? TITLE_CELLS + 1 : 0}>
          {one.key.map(item => (
            <Box columnGap={1}>
              <Text color={shadeColor(isGrey ? 0 : item.shade)}>■</Text>
              <Text dimColor>{item.text}</Text>
            </Box>
          ))}
        </Box>
      ) : null}
    </Box>
  )

  return (
    <Box flexDirection="column">
      {isRowForm ? (
        // the head line: the head at the left and the note at the right, where the small chart used to be
        board.head || board.note || hasMemory ? (
          <Box justifyContent="space-between" flexWrap="wrap" columnGap={3} alignItems="center">
            {board.head ? <Text dimColor>{board.head}</Text> : null}
            {board.note || hasMemory ? (
              <Box columnGap={2} alignItems="center">
                {board.note ? <Text dimColor>{board.note}</Text> : null}
                {hasMemory ? (
                  <Button key="memory" dimColor onPress={() => openMemory($)}>
                    {memoryButton}
                  </Button>
                ) : null}
              </Box>
            ) : null}
          </Box>
        ) : null
      ) : board.head || board.spark ? (
        <Box columnGap={3} flexWrap="wrap">
          {board.head ? <Text dimColor>{board.head}</Text> : null}
          {board.spark ? <Text dimColor>{board.spark}</Text> : null}
        </Box>
      ) : null}
      {dash === undefined ? null : (
        <Box columnGap={isRowForm ? 1 : TILE_GAP} flexWrap={isRowForm ? 'nowrap' : 'wrap'}>
          {dash.tiles.map(tile)}
        </Box>
      )}
      {dash?.cost == null ? null : bar(dash.cost)}
      {dash?.mix == null ? null : bar(dash.mix)}
      {dash?.gap ? <Text dimColor>{dash.gap}</Text> : null}
      {board.empty ? <Text dimColor>{board.empty}</Text> : null}
      {board.rows.filter(hasWords).map(draw)}
      {board.more && !isRowForm ? <Text dimColor>{board.more}</Text> : null}
      {dash === undefined && board.total && hasWords(board.total) ? draw(board.total) : null}
      {isRowForm && (value !== '' || hasTotals || hasReport) ? (
        // one footer line: what the plan was worth (else the totals) at the left, the report button at the right
        <Box justifyContent="space-between" flexWrap="wrap" columnGap={2} alignItems="center">
          {value !== '' ? <Text dimColor>{value}</Text> : hasTotals ? <Text dimColor>{board.totals}</Text> : null}
          {hasReport ? (
            <Button key="report" dimColor onPress={() => pressReport($)}>
              {reportLabel}
            </Button>
          ) : null}
        </Box>
      ) : null}
      {!isRowForm && hasTotals ? <Text dimColor>{board.totals}</Text> : null}
      {!isRowForm && board.note ? <Text dimColor>{board.note}</Text> : null}
      {said}
    </Box>
  )
}
