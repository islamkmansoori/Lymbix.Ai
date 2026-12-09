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
  // The words of the `row` form: the switch's two states in a word (`On`, `Off`), what it is called, the two states of
  // the agents, the two buttons of a folded row, and the dim words of a folded row. An older router sends none.
  on_short?: string
  off_short?: string
  ready?: string
  paused?: string
  show?: string
  hidden?: string
  mode?: string
  // The label of the button that opens the person's own report (`My report`). An older router sends none.
  report?: string
}

// What the agents are doing, in the router's words, and how it reads: `good` is drawn in the success color.
export type Activity = { text: string; tone: Tone }

// The currency the figures are shown in, as `routing --json` and `currency --json` send it. `value` is what the person
// chose (`auto` or an ISO code), `shown` the code in use now, `symbol` how a figure starts, `rate` the units of it per
// US dollar, `as_of` the date of the rates, `detected` the currency found for this machine while `value` is `auto`
// (else empty), `stale` whether the rates are old, `note` the router's one line about the rate. The money strings of
// the row and the board are already converted by the router; the module never converts or formats money.
export type Currency = {
  value: string
  shown: string
  symbol: string
  rate: number
  as_of: string
  detected: string
  stale: boolean
  note: string
  choices: Choice[]
}

// One point of the explainer: a short label (it may be empty) and the words after it.
// `icon` names a small picture drawn before the point (`spark`, `shield`, `flask`, `lock`, `figures`, `pause`, or empty
// for none); an older copy of the router sends none.
export type About = { label: string; text: string; icon?: string }

// The person's plan, as the router knows it: its name (and where the name came from), the monthly fee the person typed
// once (`fee`, in `currency`; `is_set` says whether there is one, `fee_text` is how it reads), the day the plan month
// starts, and the words of the fee field: its label, its placeholder, its button and the question to show while no fee is
// set. An older copy of the router sends none.
export type Plan = {
  name: string
  name_from: string
  fee: number
  currency: string
  is_set: boolean
  fee_text: string
  cycle_day: number
  label: string
  placeholder: string
  save: string
  ask: string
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
  // The explainer as labelled points, drawn one line each; the same content as `explain`, which an older copy of the
  // router sends alone (the module then draws `explain`).
  about?: About[]
  // One more line under the sections of the explainer; empty or missing: none.
  about_note?: string
  // The person's plan and fee (the `row` form's fee field); an older copy of the router sends none.
  plan?: Plan
  // What the agents are doing (the `row` form), and the figure of the row for while the board has none.
  activity?: Activity
  figure?: Ticker | null
  // The row as one small status line, for while it is closed (`band` is `line`).
  line?: string
  // The row in its small form, for while it is closed (`band` is `compact`), before the board has answered.
  chips?: Chips
  // The currency of the figures and its picker; an older copy of the router sends none.
  currency?: Currency
  said: string
  timing: { after_start_ms: number }
  ok: boolean
  problem: string
}

// The figure in the row. `detail` is a second, quieter piece of it, drawn dim after the arrow; an older copy of the
// router sends none.
export type Ticker = {
  text: string
  tone: Tone
  arrow: string
  arrow_tone: Tone
  estimate?: boolean
  detail?: string
}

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
  // `state` (`starting`, `working`, `done` or `stopped`) picks the picture that replaces `mark`; it is never shown as
  // words. `status` is the word of the `status` column and `status_tone` its colour. An older router sends none.
  state?: string
  status?: string
  status_tone?: Tone
}

// The colour of a piece of a bar, as the router numbers it: 0 the neutral one (what was spent), 1 to 4 the models
// (cheaper families first; the router decides which model gets which), 5 a saving, 6 a cost above the baseline.
export type Piece = { cells: number; shade: number }

// One item of a bar's key: its colour and its words (`Sonnet 5.5 · 34`).
export type KeyItem = { shade: number; text: string }

// A bar: its title, its pieces (the cells of all of them add up to the bar's width), the words beside it and its key.
export type Bar = { title: string; pieces: Piece[]; text: string; key: KeyItem[] }

// One tile of the dashboard's top row: a figure and what it is.
export type Tile = { value: string; label: string; tone: Tone; arrow?: string; arrow_tone?: Tone }

// The board's summary, in the little room it takes: three tiles, what the choices cost against what they would have
// cost on the chat's own model (`cost`, null until some agent has an estimate), which models the agents got (`mix`,
// null until some agent has one) and one line saying what is left out of the figures (`gap`, empty when nothing is).
export type Dash = { tiles: Tile[]; cost: Bar | null; mix: Bar | null; gap: string }

// One tile of the Memory section: its figure, what it counts and a short note (`12`, `Saved`, `exchanges in 4 topics`).
export type MemoryTile = { key: string; label: string; value: string; note: string }

// One of the two bars of the Memory section: its words, the size in words, and its pieces on one scale of cells (the
// cells of the pieces of a bar add up to the same number in both). Shade 0 is the whole saved conversation, 1 the
// piece put back, 7 the empty rest of the bar. The two bars compare sizes only (characters / 4, an estimate).
export type MemoryBar = { key: string; label: string; text: string; pieces: Piece[] }

// The Memory section of the board (Lymbix memory), every word and figure the router's. `bars` is empty until something
// was saved and something was put back. `switch` is the button that turns memory on or off for this folder (`to` is
// the word `memory` is then run with, `command` how the command line says it). `path` is the index file ("" until it
// is built). An older copy of the router sends none.
export type Memory = {
  state: 'on' | 'off'
  title: string
  status: string
  switch: { to: 'on' | 'off'; label: string; command: string }
  command: { on: string; off: string }
  button: string
  back: string
  tiles: MemoryTile[]
  whole_vs_piece: { whole: { label: string; tokens_est: number; text: string }; piece: { label: string; tokens_est: number; text: string }; method: string; note: string }
  bars: MemoryBar[]
  lines: string[]
  path: string
  path_text: string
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
  // One line of totals (for example today and this month), drawn after the list and before `note`.
  totals?: string
  // One line of what the plan cost, what its work was worth and what Lymbix added; empty when there is nothing to say.
  value?: string
  // Where the router sends it, the board is drawn as this summary and the few agents in `rows`; a board without it
  // (an older copy of the router) is drawn as before: all `rows` and the `total`.
  dash?: Dash
  // The Memory section (its own drawer, opened by the `memory` button of the footer); missing where the router has none.
  memory?: Memory
}

// The part of `live --json` that is drawn. Its `numbers` block is never read here and is not kept.
// `pulse`: the status line once per step of its motion, the length of a step in milliseconds, and how long the
// motion may go on without a new answer. `for_ms` 0 means no limit (the calm dot while nothing works: nothing has to
// be confirmed, so nothing is asked on a timer); above 0, the steps stop when no new answer comes in that time.
// `lines` is empty where nothing moves.
export type Pulse = { lines: string[]; ms: number; for_ms: number }

// One button of the row's small form: its words, and how its mark reads.
export type Chip = { text: string; tone: Tone }

// The row in its small form, for while it is closed where `band` is `compact`: two buttons, each a mark and a few
// words. A press on `main` opens the row; a press on `agents` opens the live board (`null`: no such button, as
// while routing is off). `frames` holds the two marks once per step of their motion, each step `[main, agents]`;
// `steady` holds the two marks shown while nothing moves. `ms` and `for_ms` read as `Pulse`'s do. `frames` is
// empty where nothing moves.
export type Chips = {
  main: Chip
  agents: Chip | null
  frames: string[][]
  steady: string[]
  ms: number
  for_ms: number
}

// The cold-chat line (`cold` of `live --json`): whether the chat's prompt cache has gone cold, or the model was changed
// while it is warm, and the one sentence the row shows then. `show` and `text` are all the drawing reads; `state`
// (`warm`, `cold` or `unknown`), `kind` (the line's reason, or empty), `tokens` (the conversation's size at the last
// reply), `lifetime` (seconds, 0 unknown), `idle_s` and `switched` are the router's, for a reader of the answer.
// `check_ms` is how often the row looks again with no program run; `cold_in_ms` how long until the router would call the
// chat cold if nothing happens (0: it already is, or never). Missing where the line is switched off or the router is older.
export type Cold = {
  state: string
  show: boolean
  kind: string
  text: string
  tokens: number
  lifetime: number
  idle_s: number
  switched: boolean
  check_ms: number
  cold_in_ms: number
}

export type Live = {
  ticker: Ticker | null
  board: Board
  refresh_ms: number
  line?: string
  pulse?: Pulse
  chips?: Chips
  // The agents' activity, as `Routing.activity` but fresher (`row` form).
  activity?: Activity
  // The cold-chat line; missing where it is off.
  cold?: Cold
}

// The row: the router's last answer, or why there is none, and the router's own label for that.
export type RowState = { answer: Routing | null; trouble: string; broken: string }

// The board: the router's last answer, and whether the call after it failed.
export type BoardState = { answer: Live | null; isStale: boolean }

declare module 'claude-code' {
  interface PluginState {
    'lymbix-ai': {
      row: Shaped<RowState>
      board: Shaped<BoardState>
      // What is open: `help`, `live` or `memory` under the row, `row` for the row alone, or nothing (an empty string).
      // Where the rules make the row one status line (`band` is `line`), nothing open means no row is drawn.
      // Where they make it small (`band` is `compact`), nothing open means the two buttons are drawn.
      open: string
      // Which step of its motion the small row shows: an index into `chips.frames`, or -1 for the steady marks.
      beat: number
      // Whether the switch's choices are open in the row (the `row` form), and whether the row is folded away.
      choosing: boolean
      folded: boolean
    }
  }
}
