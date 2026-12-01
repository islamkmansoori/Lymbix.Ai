// The `$.state` contract of the row above the prompt box, and the shapes of the two answers it is drawn from:
// `scripts/router.py routing --json` and `scripts/router.py live --json`. Every field name here is router.py's.
// The module in `hooks/` draws these values as they came. It holds no rule, no price and no wording of a figure.

// One choice of the picker, and the phone's one button.
export type Choice = { value: string; label: string }

// How a figure reads: the module turns `good`, `bad` and `plain` into three theme colors and nothing else.
export type Tone = 'good' | 'bad' | 'plain'

// The words on the row's controls. The last three are drawn where the router sends them: the state in one word
// (where the switch cannot act), and the line a slash command answers a word it does not know with.
export type Words = {
  help: string
  help_open: string
  live: string
  live_open: string
  link: string
  broken: string
  stale: string
  on?: string
  off?: string
  usage?: string
  close?: string
}

// What `routing --json` answers.
export type Routing = {
  on: boolean
  where: string
  by: string
  by_version: string
  can_switch: boolean
  why: string
  band: string
  name: string
  last: { chosen: string; time: string } | null
  count: number
  version: string
  home: string
  value: string
  choices: Choice[]
  flip: Choice
  words: Words
  explain: string[]
  // The row as one small status line, for while it is closed (`band` is `line`).
  line?: string
  said: string
  timing: { after_start_ms: number }
  ok: boolean
  problem: string
}

// The figure in the row.
export type Ticker = { text: string; tone: Tone; arrow: string; arrow_tone: Tone; estimate?: boolean }

// One column of the board. A column with `min_columns` is left out of a narrower row.
export type Column = { key: string; width: number; align?: string; min_columns?: number }

// One line of the board: a helper, or the total (which alone has an arrow).
export type Line = {
  id?: string
  mark: string
  title: string
  model: string
  tokens: string
  saved: string
  tone: Tone
  arrow?: string
  arrow_tone?: Tone
}

export type Board = {
  head: string
  spark: string
  columns: Column[]
  rows: Line[]
  more: string
  total: Line | null
  note: string
  empty: string
}

// The part of `live --json` that is drawn. Its `numbers` block is never read here and is not kept.
// `pulse`: the status line once per step of its motion, the length of a step in milliseconds, and how long the
// motion may go on without a new answer. `for_ms` 0 means no limit (the calm dot while nothing works: nothing has to
// be confirmed, so nothing is asked on a timer); above 0, the steps stop when no new answer comes in that time.
// `lines` is empty where nothing moves.
export type Pulse = { lines: string[]; ms: number; for_ms: number }
export type Live = { ticker: Ticker | null; board: Board; refresh_ms: number; line?: string; pulse?: Pulse }

// The row: the router's last answer, or why there is none, and the router's own label for that.
export type RowState = { answer: Routing | null; trouble: string; broken: string }

// The board: the router's last answer, and whether the call after it failed.
export type BoardState = { answer: Live | null; isStale: boolean }

declare module 'claude-code' {
  interface PluginState {
    'lymbix-ai': {
      row: Shaped<RowState>
      board: Shaped<BoardState>
      // What is open: `help` or `live` under the row, `row` for the row alone, or nothing (an empty string).
      // Where the rules make the row one status line (`band` is `line`), nothing open means no row is drawn.
      open: string
    }
  }
}
