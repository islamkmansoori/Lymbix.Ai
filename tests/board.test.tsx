// Tests for the live board under the row (hooks/board.tsx), and for when the router is asked for it again.
// Run: claude plugin test .
// Nothing sits beneath the plugin here: each hook below stands for the engine, and the `process.run` one stands
// for `scripts/router.py live`, answering with the fields `live --json` prints (the script's own behaviour is
// checked by tests/test_router.py). The clock is mocked: it moves only when a test moves it. The row itself
// has its own file, tests/band.test.tsx.
import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import { MARK, bar as barSvg, headline, icon, words, wordsWidth } from '../hooks/art'

const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const
const HOME = 'https://github.com/islamkmansoori/Lymbix.Ai'
const EXPLAIN = [
  'Lymbix picks the model for agents only: the side tasks Claude starts (subagents).',
  'Your main chat is not changed. Its model is the one you pick (model picker or /model).',
  'Savings shown are estimates at API list prices. They are not your bill.',
]
const PULSE_A = '● Auto model: On · 1 agent working · est. +$0.31 ▲ · /routing'
const PULSE_B = '○ Auto model: On · 1 agent working · est. +$0.31 ▲ · /routing'
const STEADY = '● Auto model: On · est. +$0.31 ▲ · /routing'
const OFF_LINE = '○ Auto model: Off · /routing'
const STALE = 'The board could not be updated. /routing says why.'
const HEAD = 'Live · this chat · main chat on Opus 5.5 (your pick)'
const NOTE = "est. = the same tokens on your main chat's model, at list prices. Not your bill."
const NO_HELPERS = 'No agents yet in this chat. When Claude starts one, it shows here with its model.'
const READING = "Reading this chat's records (first time only)."
const HELPER_MS = 5000 // how long the stand-in's helper runs, on the mocked clock
// The one call the module makes for the board, and the one for the board as text.
const ASK = 'live --json --session S1 --transcript /chats/S1.jsonl'
const ASK_TEXT = 'live --session S1 --transcript /chats/S1.jsonl'

const BAND = {
  plugin: 'lymbix-ai',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 12,
    bodyColumns: 80,
    scroll: { offset: 0, bodyRows: 12 },
    view: {},
  },
} as const

// A slash command as a person types it at the prompt.
const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 80 } } as const
const TURN_END = { answer: 'done', durationMs: 1, isAborted: false, turnId: 'T1', reason: 'answer' } as const
const HELPER = { tool: 'Agent', description: 'Write the tests', prompt: 'Write the tests for the parser.' } as const

const COLUMNS = [
  { key: 'title', width: 28 },
  { key: 'model', width: 20, min_columns: 67 },
  { key: 'tokens', width: 10, align: 'end', min_columns: 79 },
  { key: 'saved', width: 13, align: 'end' },
]
const row = (mark: string, title: string, model: string, tokens: string, saved: string, tone: string) => ({
  id: `toolu_${title.length}`,
  mark,
  title,
  model,
  tokens,
  saved,
  tone,
})
// A total with nothing to add up, as the router sends it before any helper: it takes no row on the board.
const NO_TOTAL = { ...row('', '', '', '', '', 'plain'), arrow: '', arrow_tone: 'plain' }

// A board with nothing on it.
const NO_BOARD = { head: '', spark: '', columns: COLUMNS, rows: [], more: '', total: NO_TOTAL, note: '', empty: '' }

// What the router answers about the chat, by what has happened in it.
const SCENES = {
  // Before any helper.
  none: {
    complete: true,
    ticker: null,
    board: { ...NO_BOARD, head: HEAD, empty: NO_HELPERS },
    refresh_ms: 0,
  },
  // A long chat whose records are still being read: no figure yet, and soon asked again.
  reading: {
    complete: false,
    ticker: null,
    board: { ...NO_BOARD, empty: READING },
    refresh_ms: 250,
  },
  // Three helpers, one still working. The third is of a type that gets no estimate.
  three: {
    complete: true,
    ticker: { text: 'est. +$0.31', tone: 'good', arrow: '▲', arrow_tone: 'good' },
    board: {
      head: HEAD,
      spark: '▁▁▅▆█',
      columns: COLUMNS,
      rows: [
        row('●', 'Write the tests', 'Sonnet 5.5 · medium', '132,000', 'est. +$0.10', 'good'),
        row('✓', 'Find the login code', 'Sonnet 5.5 · medium', '376,000', 'est. +$0.21', 'good'),
        row('✓', 'Summarise the changelog', 'Sonnet 5.5 · medium', '9,100', 'no estimate', 'plain'),
      ],
      more: '',
      total: {
        ...row('', 'Total · 3 agents, 1 working', '2 with an estimate', '517,100', 'est. +$0.31', 'good'),
        arrow: '▲',
        arrow_tone: 'good',
      },
      note: NOTE,
      empty: '',
    },
    refresh_ms: 3000,
  },
  // A helper on a dearer model than the chat's: a loss. Two older helpers are counted in the total only.
  loss: {
    complete: true,
    ticker: { text: 'est. -$0.12', tone: 'bad', arrow: '▼', arrow_tone: 'bad' },
    board: {
      head: 'Live · this chat · main chat on Sonnet 5.5 (your pick)',
      spark: '█▁',
      columns: COLUMNS,
      rows: [row('●', 'Review the payment change', 'Opus 5.5 · high', '30,900', 'est. -$0.12', 'bad')],
      more: '+2 earlier (in the total)',
      total: {
        ...row('', 'Total · 3 agents, 1 working', '1 with an estimate', '30,900', 'est. -$0.12', 'bad'),
        arrow: '▼',
        arrow_tone: 'bad',
      },
      note: NOTE,
      empty: '',
    },
    refresh_ms: 3000,
  },
} as const

// The numbers behind the board, as the router sends them. The module never reads them.
const NUMBERS = {
  main: { model: 'claude-opus-5-5', effort: 'high' },
  tasks: [
    {
      id: 'toolu_02',
      agent: 'a2',
      type: 'general-purpose',
      chosen: 'sonnet/medium',
      ran_on: 'claude-sonnet-5-5',
      status: 'working',
      started: '2026-11-30T06:01:30.000Z',
      last: '2026-11-30T06:02:58.000Z',
      starter: 'claude-opus-5-5',
      replies: 4,
      tokens: { input: 9000, output: 3000, cache_read: 118000, cache_write: 2000, total: 132000 },
      cost_usd: 0.1,
      baseline_usd: 0.2,
      saved_usd: 0.1,
      why_not: '',
      unpriced_replies: 0,
    },
  ],
  total: {
    tasks: 3,
    working: 1,
    with_estimate: 2,
    tokens: 517100,
    cost_usd: 0.307,
    baseline_usd: 0.614,
    saved_usd: 0.307,
    change_usd: 0.05,
    move: 'up',
  },
  series: [
    [1795341630, 0.0],
    [1795341660, 0.207],
    [1795341720, 0.257],
    [1795341780, 0.307],
  ],
}

const ran = (exitCode: number, stdout: string) => ({
  exitCode,
  stdout,
  stderr: '',
  isStdoutTruncated: false,
  isStderrTruncated: false,
})

// Stands for the engine and for the router: answers every call the module makes, and remembers them.
const engine = (on: On, scene: keyof typeof SCENES) => {
  const clock = mock.clock(on)
  const calls: string[][] = []
  // `slowMs`: how long the router takes to answer. `running` and `most`: its calls under way now, and at most.
  // `liveError`: the board's own failure (`live` answers an error with no label, as the router does when a
  // record is not what it expects). `isRefused`: the engine cannot start the command at all, and says so by
  // rejecting. `isOff`: routing is switched off, so the router sends no figure.
  // `band`: how the rules show the row. `pulse`: the frames the router sends with the line (none: no beat).
  const world = {
    scene,
    hasPython: true,
    slowMs: 0,
    running: 0,
    most: 0,
    liveError: '',
    isRefused: false,
    isOff: false,
    band: 'always',
    newWords: false, // the words of the `row` form, as the router of 0.15.0 sends them
    routingExtra: {} as Record<string, unknown>, // more fields of the routing answer (the `row` form's)
    liveExtra: {} as Record<string, unknown>, // more fields of the live answer
    limits: [] as { kind: string; percentUsed: number; resetsAt?: string }[], // the plan's windows, as the engine has them
    feeAnswer: { ok: true, said: 'Plan fee kept.', problem: '' } as Record<string, unknown>, // what `plan` answers
    valueAnswer: { ok: true, said: 'Your report is open.', problem: '' } as Record<string, unknown>, // what `value` answers
    valueMs: 0, // how long `value` takes
    memoryAnswer: { ok: true, on: false, lines: ['Memory is now OFF in this folder, for you alone.'] } as Record<string, unknown>, // what `memory on|off` answers
    pulse: null as { lines: string[]; ms: number; for_ms: number } | null,
    rowChips: null as unknown, // the same, as the row's own answer sends them
    chips: null as unknown, // the small row's buttons and marks, as the board sends them (none: left out)
    chatModel: '', // the model the chat is set to now, as the engine says it ('' it cannot say)
    // Changes the board before it is sent, for the dashboard's cases: `(board) => board with a `dash``.
    tweak: null as ((board: Record<string, unknown>) => Record<string, unknown>) | null,
  }
  // What the status line read after each change; `undefined` stands for no line.
  const statuses: (string | undefined)[] = []
  const routing = () => ({
    on: !world.isOff,
    where: world.isOff ? 'switch' : 'default',
    by: 'plugin',
    by_version: '0.12.0',
    can_switch: true,
    why: '',
    band: world.band,
    name: 'Lymbix',
    last: { chosen: 'sonnet/medium', time: '2026-11-30T10:00:30' },
    count: 3,
    version: '0.12.0',
    home: HOME,
    value: world.isOff ? 'off' : 'on',
    choices: [
      { value: 'on', label: 'On (agents only)' },
      { value: 'off', label: 'Off' },
    ],
    flip: { value: 'off', label: 'Turn off' },
    words: {
      help: 'What is this?',
      help_open: 'Hide',
      live: 'Live',
      live_open: 'Hide live',
      link: 'GitHub',
      on: 'On',
      off: 'Off',
      broken: 'Lymbix is not working.',
      stale: STALE,
      usage: 'Use /routing, /routing on, /routing off, /routing help or /routing live.',
      ...(world.newWords
        ? {
            close: 'Close',
            on_short: 'On',
            off_short: 'Off',
            ready: 'Ready',
            paused: 'Paused',
            show: 'Show',
            hidden: 'Lymbix-AI is hidden',
            mode: 'Mode',
            report: 'My report',
          }
        : {}),
    },
    explain: EXPLAIN,
    ...world.routingExtra,
    ...(world.rowChips === null ? {} : { chips: world.rowChips }),
    said: '',
    timing: { after_start_ms: 1500 },
    ok: true,
    problem: '',
  })
  const live = () => ({
    live: 1,
    version: '0.12.0',
    session: 'S1',
    found: true,
    routing: routing(),
    ...SCENES[world.scene],
    ...(world.tweak === null ? {} : { board: world.tweak({ ...SCENES[world.scene].board }) }),
    ...(world.chips === null ? {} : { chips: world.chips }),
    ...world.liveExtra,
    line: world.isOff ? OFF_LINE : world.pulse === null ? STEADY : world.pulse.lines[0],
    ...(world.isOff ? { pulse: { lines: [], ms: 0, for_ms: 0 } } : world.pulse === null ? {} : { pulse: world.pulse }),
    numbers: NUMBERS,
    took_ms: 1.6,
  })
  // `live` without `--json`: the same board as lines of text.
  const lines = () => {
    const { board } = SCENES[world.scene]

    return [board.head, board.empty, ...board.rows.map(one => `${one.mark} ${one.title}  ${one.saved}`), board.note]
      .filter(Boolean)
      .join('\n')
  }

  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'S1' }))
  on('session.info', () => ({ value: { transcriptPath: '/chats/S1.jsonl' } }))
  // The model the chat is set to, as the engine says it: empty (the engine cannot say) unless a test sets one.
  on('session.model', () => ({ value: world.chatModel }))
  on('command.register', () => ({ value: { command: 'routing' } }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('tool.call', async () => {
    await clock.sleep(HELPER_MS)

    return { result: { status: 'completed' } }
  })
  const toasts: string[] = []

  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('session.usage', () => ({ value: { startedAt: 0, context: { percent: 0 }, rateLimits: world.limits, cost: undefined } }) as never)
  on('ui.status', (_, e) => {
    statuses.push(e.text)

    return { value: undefined }
  })
  on('process.run', async (_, e) => {
    const args = e.argv.slice(e.argv.findIndex(word => word.endsWith('scripts/router.py')) + 1)

    calls.push([...args])
    world.running += 1
    world.most = Math.max(world.most, world.running)

    if (world.slowMs > 0) {
      await clock.sleep(world.slowMs)
    }

    world.running -= 1

    if (world.isRefused) {
      throw new Error('spawn python3 ENOENT')
    }

    if (args[0] === 'routing' && (args[1] === 'on' || args[1] === 'off')) {
      world.isOff = args[1] === 'off'
    }

    if (!world.hasPython) {
      return { value: ran(127, '') }
    }

    if (args[0] === 'plan') {
      return { value: ran(world.feeAnswer.ok === false ? 1 : 0, JSON.stringify(world.feeAnswer)) }
    }

    if (args[0] === 'memory') {
      return { value: ran(world.memoryAnswer.ok === false ? 1 : 0, JSON.stringify(world.memoryAnswer)) }
    }

    if (args[0] === 'value') {
      if (world.valueMs > 0) {
        await clock.sleep(world.valueMs)
      }

      return { value: ran(0, JSON.stringify(world.valueAnswer)) }
    }

    if (args[0] === 'live' && world.liveError !== '') {
      return { value: ran(2, args.includes('--json') ? JSON.stringify({ error: world.liveError }) : world.liveError) }
    }

    if (args[0] === 'live') {
      const answer = world.isOff ? { ...live(), ticker: null } : live()

      return { value: ran(0, args.includes('--json') ? JSON.stringify(answer) : lines()) }
    }

    return { value: ran(0, args.includes('--json') ? JSON.stringify(routing()) : EXPLAIN.join('\n')) }
  })

  // How many times the router was asked for the board.
  const asked = () => calls.filter(c => c.join(' ') === ASK).length

  return { calls, clock, world, asked, statuses, toasts }
}

test('Live opens the board under the row and closes the explainer; before any helper it says so', async ($, on) => {
  const { asked } = engine(on, 'none')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect(await ui.find({ type: 'Text', text: NO_HELPERS }), surface).toBeUndefined()
    await ui.press({ key: 'help' })
    expect(await ui.find({ type: 'Text', text: EXPLAIN[0] }), surface).toBeDefined()

    await ui.press({ key: 'live' })
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Hide live')
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?')
    expect(await ui.find({ type: 'Text', text: EXPLAIN[0] }), surface).toBeUndefined()
    expect((await ui.find({ type: 'Text', text: NO_HELPERS }))?.props.dimColor, surface).toBe(true)
    expect(await ui.find({ type: 'Text', text: HEAD }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /est\.|Total/ }), surface).toBeUndefined()
    // No line of columns is drawn for a total that has no words: the board is its head and its one sentence.
    expect((await ui.findAll({ type: 'Box' })).filter(box => box.props.width !== undefined), surface).toEqual([])

    await ui.press({ key: 'help' }) // and the explainer closes the board
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Live')
    expect(await ui.find({ type: 'Text', text: NO_HELPERS }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: EXPLAIN[0] }), surface).toBeDefined()

    await ui.press({ key: 'live' })
    await ui.press({ key: 'live' }) // pressed again, the board closes
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Live')
    expect(await ui.find({ type: 'Text', text: NO_HELPERS }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: EXPLAIN[0] }), surface).toBeUndefined()
    await ui.unmount()
  }

  expect(asked()).toBe(1 + SURFACES.length * 2) // once at the start, and once for each time the board opened
})

test('the board draws the rows the router sent, each figure in the color of its tone', async ($, on) => {
  engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const colorsOf = async (text: string) => (await ui.findAll({ type: 'Text', text })).map(found => found.props.color)

    expect(await ui.find({ type: 'Text', text: 'Total · 3 agents, 1 working' }), surface).toBeUndefined() // closed
    await ui.press({ key: 'live' })

    for (const text of [
      HEAD,
      '▁▁▅▆█',
      '● Write the tests',
      '✓ Find the login code',
      '✓ Summarise the changelog',
      'Sonnet 5.5 · medium',
      '132,000',
      '376,000',
      '9,100',
      'Total · 3 agents, 1 working',
      '2 with an estimate',
      '517,100',
      NOTE,
    ]) {
      expect(await ui.find({ type: 'Text', text }), `${surface}: ${text}`).toBeDefined()
    }

    expect(await colorsOf('est. +$0.10'), surface).toEqual(['success'])
    expect(await colorsOf('est. +$0.21'), surface).toEqual(['success'])
    expect(await colorsOf('no estimate'), surface).toEqual(['inactive'])
    expect(await colorsOf('est. +$0.31'), surface).toEqual(['success', 'success']) // in the row, and the total
    expect(await colorsOf('▲'), surface).toEqual(['success', 'success'])
    expect(await ui.find({ type: 'Text', text: STALE }), surface).toBeUndefined()

    // Each column is a box of the width the router gave; the two it marked `end` hold their text at the far side.
    const boxes = await ui.findAll({ type: 'Box' })
    const columns = [28, 20, 10, 13].map(width => boxes.filter(box => box.props.width === width))

    expect(columns.map(found => found.length), surface).toEqual([4, 4, 4, 4]) // three helpers and the total
    expect(columns.map(found => found[0]?.props.justifyContent), surface).toEqual([
      'flex-start',
      'flex-start',
      'flex-end',
      'flex-end',
    ])
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a loss is in the error color with its arrow down, and the line for earlier helpers is shown', async ($, on) => {
  engine(on, 'loss')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const colorsOf = async (text: string) => (await ui.findAll({ type: 'Text', text })).map(found => found.props.color)

    await ui.press({ key: 'live' })
    // In the row, on the helper's line and on the total.
    expect(await colorsOf('est. -$0.12'), surface).toEqual(['error', 'error', 'error'])
    expect(await colorsOf('▼'), surface).toEqual(['error', 'error'])
    expect(await ui.find({ type: 'Text', text: '● Review the payment change' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'Opus 5.5 · high' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: '+2 earlier (in the total)' }), surface).toBeDefined()
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a narrow row leaves out the columns the router marked: tokens first, then the model', async ($, on) => {
  engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await $.command.run({ command: 'routing', args: 'live', ...TYPED })

  for (const surface of SURFACES) {
    for (const [bodyColumns, hasModel, hasTokens] of [
      [79, true, true],
      [78, true, false],
      [67, true, false],
      [66, false, false],
      [40, false, false],
    ] as const) {
      const ui = await $.ui.mount({ ...BAND, surface, props: { ...BAND.props, bodyColumns } })
      const where = `${surface} at ${bodyColumns}`

      expect((await ui.find({ type: 'Text', text: 'Sonnet 5.5 · medium' })) !== undefined, where).toBe(hasModel)
      expect((await ui.find({ type: 'Text', text: '2 with an estimate' })) !== undefined, where).toBe(hasModel)
      expect((await ui.find({ type: 'Text', text: '132,000' })) !== undefined, where).toBe(hasTokens)
      expect((await ui.find({ type: 'Text', text: '517,100' })) !== undefined, where).toBe(hasTokens)
      expect(await ui.find({ type: 'Text', text: '● Write the tests' }), where).toBeDefined()
      expect(await ui.find({ type: 'Text', text: 'est. +$0.10' }), where).toBeDefined()
      await ui.unmount()
    }
  }
})

test('board closed: no timer; the router is asked as a helper starts, as it returns, as a turn ends', async ($, on) => {
  const { asked, calls, clock } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(asked()).toBe(1) // once, at the start
  await clock.advance(60000)
  expect(asked()).toBe(1) // the router's interval is 3 seconds, and nobody is looking

  const helper = $.tool.call(HELPER)

  await clock.advance(1499)
  expect(asked()).toBe(1)
  await clock.advance(1)
  expect(asked()).toBe(2) // 1.5 seconds after the helper call began: the delay the router gave
  await clock.advance(HELPER_MS - 1501)
  expect(asked()).toBe(2)
  await clock.advance(1)
  await helper
  await clock.settle()
  expect(asked()).toBe(3) // when it returned

  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(asked()).toBe(4) // when a turn ended
  await clock.advance(60000)
  expect(asked()).toBe(4)
  expect(calls.length).toBe(4) // and nothing else was run
})

test('with the board open the router is asked again at its own interval, and closing stops that', async ($, on) => {
  const { asked, clock, world } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const before = asked()

    world.scene = 'three'
    await ui.press({ key: 'live' })
    expect(asked() - before, surface).toBe(1) // opening asks at once
    await clock.advance(2999)
    expect(asked() - before, surface).toBe(1)
    await clock.advance(1)
    expect(asked() - before, surface).toBe(2) // 3 seconds: a helper is working
    await clock.advance(6000)
    expect(asked() - before, surface).toBe(4)

    world.scene = 'reading' // a long chat is being read: the router asks to be called again sooner
    await clock.advance(3000)
    expect(asked() - before, surface).toBe(5)
    expect(await ui.find({ type: 'Text', text: READING }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: /est\./ }), surface).toBeUndefined() // no figure until all is read
    await clock.advance(250)
    expect(asked() - before, surface).toBe(6)

    world.scene = 'none' // nothing is working: the router names no interval, so no timer
    await clock.advance(250)
    expect(asked() - before, surface).toBe(7)
    await clock.advance(60000)
    expect(asked() - before, surface).toBe(7)

    world.scene = 'three'
    await $.turn.complete(TURN_END) // something happened: asked again, and the timer is back
    await clock.settle()
    expect(asked() - before, surface).toBe(8)
    await clock.advance(3000)
    expect(asked() - before, surface).toBe(9)

    await ui.press({ key: 'live' }) // closed
    await clock.advance(60000)
    expect(asked() - before, surface).toBe(9)

    await ui.press({ key: 'live' })
    expect(asked() - before, surface).toBe(10)
    await ui.press({ key: 'help' }) // the explainer takes the board's place: closed as well
    await clock.advance(60000)
    expect(asked() - before, surface).toBe(10)
    await ui.press({ key: 'help' })
    await ui.unmount()
  }
})

test('the router is never asked twice at once: what happens during a call is one more call after it', async ($, on) => {
  const { asked, calls, clock, world } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await ui.press({ key: 'live' }) // the board is open: the timer is due in 3 seconds
  world.slowMs = 400 // from here on each answer takes 0.4 seconds
  world.most = 0

  const before = asked()
  const start = calls.length

  for (let i = 0; i < 5; i += 1) {
    void $.turn.complete(TURN_END) // five turns end at once
  }

  void $.command.run({ command: 'routing', args: 'live', ...TYPED }) // and the person asks for the board as text
  await clock.settle()
  expect([asked() - before, world.running]).toEqual([1, 1]) // one call for the five
  await clock.advance(399)
  expect([asked() - before, calls.length - start, world.running]).toEqual([1, 1, 1])
  await clock.advance(1) // answered: the call for the text runs next, alone
  expect([asked() - before, calls.length - start, world.running]).toEqual([1, 2, 1])
  expect(calls[calls.length - 1]?.join(' ')).toBe(ASK_TEXT)
  await clock.advance(400) // then the one call that stands for the four turns that ended meanwhile
  expect([asked() - before, world.running]).toEqual([2, 1])
  await clock.advance(400) // and one more: the command opened the board during that call
  expect([asked() - before, world.running]).toEqual([3, 1])
  await clock.advance(400)
  expect([asked() - before, world.running]).toEqual([3, 0]) // all quiet
  await clock.advance(2999) // the timer runs from the last answer: nothing piled up behind it
  expect(asked() - before).toBe(3)
  await clock.advance(1)
  expect([asked() - before, world.running]).toEqual([4, 1])
  await clock.advance(60000)
  expect(world.most).toBe(1)
  expect(calls.slice(start).every(c => c[0] === 'live')).toBe(true)
  await ui.unmount()
})

test("no answer from the router: the last board stays, in grey, with the router's sentence under it", async ($, on) => {
  const { clock, world } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const colorsOf = async (text: string) => (await ui.findAll({ type: 'Text', text })).map(found => found.props.color)

    await ui.press({ key: 'live' })
    world.hasPython = false
    await $.turn.complete(TURN_END)
    await clock.settle()

    expect((await ui.find({ type: 'Text', text: STALE }))?.props.dimColor, surface).toBe(true)
    expect((await ui.find({ type: 'Text', text: '● Write the tests' }))?.props.dimColor, surface).toBe(true)
    expect((await ui.find({ type: 'Text', text: '132,000' }))?.props.dimColor, surface).toBe(true)
    expect(await colorsOf('est. +$0.10'), surface).toEqual(['inactive'])
    expect(await colorsOf('est. +$0.31'), surface).toEqual(['success', 'inactive']) // the row keeps its last figure
    expect(await colorsOf('▲'), surface).toEqual(['success', 'inactive'])
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Hide live') // the row itself stays

    world.hasPython = true
    await $.turn.complete(TURN_END)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: STALE }), surface).toBeUndefined()
    expect(await colorsOf('est. +$0.10'), surface).toEqual(['success'])
    expect((await ui.find({ type: 'Text', text: '● Write the tests' }))?.props.dimColor, surface).toBe(false)
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a board the router cannot read leaves the row whole: the picker, both buttons and the link stay', async ($, on) => {
  const { clock, world } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    world.liveError = "The board could not be read (KeyError: 'x')."
    await $.turn.complete(TURN_END)
    await clock.settle()

    expect(await ui.find({ type: 'Text', text: /not working/ }), surface).toBeUndefined()
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?')
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Live')
    expect(await ui.find({ type: 'Link' }), surface).toBeUndefined() // the link is on the explainer's last line

    if (surface !== 'mobile') {
      expect((await ui.find({ type: 'Select' }))?.props.value, surface).toBe('on')
    }

    world.liveError = ''
    await $.turn.complete(TURN_END)
    await clock.settle()
    await ui.unmount()
  }
})

test('after a switch to Off the figure leaves the row at once', async ($, on) => {
  const { clock } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: 'est. +$0.31' })).toBeDefined()
  await ui.select({ key: 'routing', value: 'off' })
  await clock.settle()
  expect((await ui.find({ type: 'Select' }))?.props.value).toBe('off')
  expect(await ui.find({ type: 'Text', text: 'est. +$0.31' })).toBeUndefined()
  await ui.select({ key: 'routing', value: 'on' })
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: 'est. +$0.31' })).toBeDefined()
  await ui.unmount()
})

test('a command the engine cannot start: the row says the router did not answer, and nothing throws', async ($, on) => {
  const { clock, world } = engine(on, 'three')

  world.isRefused = true
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect((await ui.find({ type: 'Text' }))?.text).toContain('its router did not answer')
  expect(await ui.find({ type: 'Select' })).toBeUndefined()
  await ui.unmount()
})

test('/routing live prints the board as the command line does, and opens it', async ($, on) => {
  const { calls } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeUndefined()
    expect(await $.command.run({ command: 'routing', args: ' Live ', ...TYPED }), surface).toEqual({
      text: [
        HEAD,
        '● Write the tests  est. +$0.10',
        '✓ Find the login code  est. +$0.21',
        '✓ Summarise the changelog  no estimate',
        NOTE,
      ].join('\n'),
    })
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Hide live')
    expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeDefined()

    await $.command.run({ command: 'routing', args: 'help', ...TYPED }) // the explainer takes its place
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Live')
    expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: EXPLAIN[0] }), surface).toBeDefined()
    await ui.press({ key: 'help' })
    await ui.unmount()
  }

  expect(calls.filter(c => c.join(' ') === ASK_TEXT).length).toBe(SURFACES.length)
})

// The heartbeat of the status line, with the rules making the row one line (`band` is `line`).
const beating = (world: { band: string; pulse: { lines: string[]; ms: number; for_ms: number } | null }, forMs = 9000) => {
  world.band = 'line'
  world.pulse = { lines: [PULSE_A, PULSE_B], ms: 700, for_ms: forMs }
}

test('the status line beats on the clock while the router gives a pulse, and asks again on its interval', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  beating(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(statuses.at(-1)).toBe(PULSE_A)
  expect(asked()).toBe(1)

  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_A)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B)

  // The router is asked again after 3 seconds, with the board shut. Its new answer does not restart the beat.
  const before = statuses.length

  await clock.advance(900)
  expect(asked()).toBe(2)
  expect(statuses.length - before).toBe(1) // one beat at 2800 ms (+A), nothing for the unchanged frames
  expect(statuses.at(-1)).toBe(PULSE_A)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B) // 3500 ms: still on the first beat's rhythm, no stutter

  await clock.advance(9000)
  expect(asked()).toBe(5) // and it keeps asking, every 3 seconds, while the pulse is given
})

test('the beat stops, and the plain line stands, when the next answer has no pulse; nothing is asked after that', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  beating(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(1400)
  world.pulse = null // the work ended
  await clock.advance(1600)
  expect(asked()).toBe(2)
  expect(statuses.at(-1)).toBe(STEADY)

  const after = statuses.length

  await clock.advance(60000)
  expect(statuses.length).toBe(after) // no beat
  expect(asked()).toBe(2) // and no asking: with no pulse nothing is asked on a timer
})

test('with no pulse in line mode the router is never asked on a timer', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  world.band = 'line'
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(statuses.at(-1)).toBe(STEADY)
  await clock.advance(60000)
  expect(asked()).toBe(1)
  expect(statuses.filter(one => one !== undefined)).toEqual([STEADY])
})

test('the beat stops by itself when no new answer comes within for_ms', async ($, on) => {
  const { clock, statuses, world } = engine(on, 'three')

  beating(world, 2000) // beats of 700 ms: the third (2100 ms) is past the limit
  world.liveError = '' // the router answers, but its next answer comes after the limit
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  world.slowMs = 60000 // the next asking never comes back in time
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_A)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_A) // the router's own steady line (its first frame), not a beat

  const after = statuses.length

  await clock.advance(10000)
  expect(statuses.length).toBe(after)
})

test('no beat while the row is open; it is back when the row closes', async ($, on) => {
  const { clock, statuses, world } = engine(on, 'three')

  beating(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B)

  await $.command.run({ command: 'routing', args: '', ...TYPED }) // the row opens: the line is taken away
  expect(statuses.at(-1)).toBeUndefined()

  const open = statuses.length

  await clock.advance(2000)
  expect(statuses.length).toBe(open)

  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(statuses.at(-1)).toBe(PULSE_A)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B)
})

test('an old board (the last call failed) stops the beat and takes the figure away', async ($, on) => {
  const { clock, statuses, world } = engine(on, 'three')

  beating(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  world.liveError = 'The records could not be read.'
  await clock.advance(3000)

  const after = statuses.length

  await clock.advance(10000)
  expect(statuses.length).toBe(after)
  expect(statuses.at(-1)).not.toBe(PULSE_A)
  expect(statuses.at(-1)).not.toBe(PULSE_B)
})

// The stand-in cannot give a hook a stale `$.state`, so these go through the module's own path: what is open is
// kept in the module as well, and an answer that arrives while the row is open must not bring the line back.
test('a live answer that arrives while the row is open sets no status text and starts no asking on a timer', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  beating(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(700)
  await $.command.run({ command: 'routing', args: '', ...TYPED }) // the row opens
  await clock.settle()

  const before = statuses.length
  const askedBefore = asked()

  await $.turn.complete(TURN_END) // an answer arrives while the row is open
  await clock.settle()
  expect(asked()).toBe(askedBefore + 1)
  await clock.advance(30000)
  expect(asked()).toBe(askedBefore + 1) // nothing is asked on a timer
  expect(statuses.slice(before).filter(one => one !== undefined)).toEqual([])
  expect(statuses.at(-1)).toBeUndefined()
})

test('closing the row while an agent still works asks the router again and the beat is back', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  beating(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await $.command.run({ command: 'routing', args: '', ...TYPED })
  await clock.advance(5000)

  const askedBefore = asked()

  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(asked()).toBe(askedBefore + 1) // asked again at once
  expect(statuses.at(-1)).toBe(PULSE_A)
  await clock.advance(700)
  expect(statuses.at(-1)).toBe(PULSE_B)
  await clock.advance(3000)
  expect(asked()).toBe(askedBefore + 2) // and on the router's interval
})

// The motion of the status line, as the router sends it: a calm dot while nothing works (four marks, no limit) and
// a turning circle while an agent works (four marks, a limit).
const IDLE = ['●', '◉', '○', '◉'].map(mark => `${mark} Auto model: On · est. +$0.31 ▲ · /routing`)
const WORK = ['◐', '◓', '◑', '◒'].map(mark => `${mark} Auto model: On · 1 agent working · est. +$0.31 ▲ · /routing`)
const calm = (world: { band: string; pulse: unknown }) => {
  world.band = 'line'
  world.pulse = { lines: IDLE, ms: 700, for_ms: 0 }
}
const turning = (world: { band: string; pulse: unknown }, forMs = 9000) => {
  world.band = 'line'
  world.pulse = { lines: WORK, ms: 300, for_ms: forMs }
}

for (const scene of ['three', 'reading'] as const) { // `reading` asks to be called again in 250 ms
  test(`the calm dot moves on the clock with no limit, and the router is never asked on a timer for it (${scene})`, async ($, on) => {
    const { asked, clock, statuses, world } = engine(on, scene) // `reading` asks to be called again in 250 ms

    calm(world)
    await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
    expect(statuses.at(-1), scene).toBe(IDLE[0])
    await clock.advance(700)
    expect(statuses.at(-1), scene).toBe(IDLE[1])
    await clock.advance(700)
    expect(statuses.at(-1), scene).toBe(IDLE[2])
    await clock.advance(700)
    expect(statuses.at(-1), scene).toBe(IDLE[3])
    await clock.advance(700)
    expect(statuses.at(-1), scene).toBe(IDLE[0])

    const count = statuses.length

    await clock.advance(70000) // far past any limit: it goes on
    expect(statuses.length - count, scene).toBe(100)
    expect(IDLE, scene).toContain(statuses.at(-1))
    expect(asked(), scene).toBe(1) // and nothing was asked on a timer

  })
}

test('idle to working changes the marks and the speed at once, and working back to idle too', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  calm(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(700) // idle position 1

  turning(world)
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(statuses.at(-1)).toBe(WORK[1]) // at once, from the same position
  expect(asked()).toBe(2)
  await clock.advance(300)
  expect(statuses.at(-1)).toBe(WORK[2]) // at the new speed
  await clock.advance(300)
  expect(statuses.at(-1)).toBe(WORK[3])
  await clock.advance(300) // 900 ms: the next asking is at 3000 ms
  expect(statuses.at(-1)).toBe(WORK[0])
  await clock.advance(2100)
  expect(asked()).toBe(3) // the working motion is kept confirmed on the router's interval

  calm(world) // the work ended
  await clock.advance(3000)
  expect(asked()).toBe(4)
  expect(IDLE).toContain(statuses.at(-1))

  const count = statuses.length

  await clock.advance(700)
  expect(statuses.length - count).toBe(1) // one step in 700 ms: the idle speed
  await clock.advance(60000)
  expect(asked()).toBe(4) // and no more askings
})

test('the for_ms stop applies to the turning circle only', async ($, on) => {
  const { clock, statuses, world } = engine(on, 'three')

  turning(world, 1000) // steps of 300 ms: the fourth (1200 ms) is past the limit
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  world.slowMs = 60000 // no new answer comes in time
  await clock.advance(900)
  expect(statuses.at(-1)).toBe(WORK[3])
  await clock.advance(300)
  expect(statuses.at(-1)).toBe(WORK[0]) // stopped on the router's steady line

  const count = statuses.length

  await clock.advance(20000)
  expect(statuses.length).toBe(count)
})

test('routing switched off stops the motion and shows the hollow dot; the calm dot is back when it is on', async ($, on) => {
  const { clock, statuses, world } = engine(on, 'three')

  calm(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(1400)
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await $.command.run({ command: 'routing', args: 'off', ...TYPED })
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(statuses.at(-1)).toBe(OFF_LINE)

  const count = statuses.length

  await clock.advance(30000)
  expect(statuses.length).toBe(count)

  await $.command.run({ command: 'routing', args: 'on', ...TYPED })
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(IDLE).toContain(statuses.at(-1))
  await clock.advance(700)
  expect(IDLE).toContain(statuses.at(-1))
})

test('opening the row stops the calm dot and closing brings it back', async ($, on) => {
  const { clock, statuses, world } = engine(on, 'three')

  calm(world)
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  await clock.advance(700)
  await $.command.run({ command: 'routing', args: '', ...TYPED })
  expect(statuses.at(-1)).toBeUndefined()

  const count = statuses.length

  await clock.advance(10000)
  expect(statuses.length).toBe(count)
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(IDLE).toContain(statuses.at(-1))

  const back = statuses.length

  await clock.advance(1400)
  expect(statuses.length - back).toBe(2)
})

// The small row (`band` is `compact`): its marks step through the router's frames on the clock, in `$.state`, and
// no status text is ever set. Each frame is [main mark, agents mark].
const MARKS = (frames: string[][]) => frames.map(one => one.join(' '))
const IDLE_FRAMES = [['●', '○'], ['◉', '○'], ['○', '○'], ['◉', '○']]
const WORK_FRAMES = [['●', '◐'], ['◉', '◓'], ['○', '◑'], ['◉', '◒']]
const compactChips = (agents: unknown, frames: string[][], ms: number, forMs: number) => ({
  main: { text: 'Auto model: On', tone: 'good' },
  agents,
  frames,
  steady: ['●', frames[0]?.[1] ?? '○'],
  ms,
  for_ms: forMs,
})
const IDLE_CHIPS = compactChips({ text: '17 agents', tone: 'plain' }, IDLE_FRAMES, 700, 0)
const WORK_CHIPS = compactChips({ text: '2 agents working', tone: 'good' }, WORK_FRAMES, 300, 9000)

// What the two buttons show now, as `main agents`.
const marksOf = async (ui: { find: (q: { type: string; key: string }) => Promise<{ props: Record<string, unknown> } | undefined> }) => {
  const open = String((await ui.find({ type: 'Button', key: 'open' }))?.props.label ?? '').split(' ')[0]
  const agents = String((await ui.find({ type: 'Button', key: 'agents' }))?.props.label ?? '').split(' ')[0]

  return `${open} ${agents}`
}

test('compact: the marks step through the frames on the clock at ms, no status text, nothing asked on a timer for the calm motion', async ($, on) => {
  const { asked, clock, statuses, world } = engine(on, 'three')

  world.band = 'compact'
  world.chips = IDLE_CHIPS
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[0])
  await clock.advance(700)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[1])
  await clock.advance(700)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[2])
  await clock.advance(700)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[3])
  await clock.advance(700)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[0])
  await clock.advance(70000) // the calm motion has no limit
  expect(IDLE_FRAMES.map(one => one.join(' '))).toContain(await marksOf(ui))
  expect(asked()).toBe(1) // and asks nothing on a timer
  expect(statuses.filter(one => one !== undefined)).toEqual([]) // no status text
  await ui.unmount()
})

test('compact: idle to working changes the marks and the speed; the working motion asks again, and stops at for_ms without a new answer', async ($, on) => {
  const { asked, clock, world } = engine(on, 'three')

  world.band = 'compact'
  world.chips = IDLE_CHIPS
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await clock.advance(700)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[1])
  world.chips = WORK_CHIPS
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(await marksOf(ui)).toBe(MARKS(WORK_FRAMES)[1]) // at once, from the same place
  expect(asked()).toBe(2)
  await clock.advance(300)
  expect(await marksOf(ui)).toBe(MARKS(WORK_FRAMES)[2]) // at the new speed
  await clock.advance(2700)
  expect(asked()).toBe(3) // the router is asked again on its interval while agents work

  // No new answer comes: the limit (9000 ms of 300 ms beats) ends the motion and the steady marks stand.
  world.slowMs = 600000
  await clock.advance(9400)
  expect(await marksOf(ui)).toBe('● ◐')

  const asks = asked()

  await clock.advance(30000)
  expect(await marksOf(ui)).toBe('● ◐')
  expect(asked()).toBe(asks)
  await ui.unmount()
})

test('compact: a stale board keeps both parts with the steady marks of its last answer; the row opening stops the motion and closing brings it back', async ($, on) => {
  const { clock, world } = engine(on, 'three')

  world.band = 'compact'
  world.chips = IDLE_CHIPS
  world.rowChips = { ...IDLE_CHIPS, frames: [], steady: ['●', '○'] } // the row's own answer, with nothing moving
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await clock.advance(1400)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[2])
  await $.command.run({ command: 'routing', args: '', ...TYPED })
  await clock.settle()
  expect(await ui.find({ type: 'Button', key: 'close' })).toBeDefined()
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[0]) // the motion starts again from its first step
  await clock.advance(700)
  expect(await marksOf(ui)).toBe(MARKS(IDLE_FRAMES)[1])

  world.chips = WORK_CHIPS
  await $.turn.complete(TURN_END)
  await clock.settle()
  world.liveError = 'The records could not be read.'
  await clock.advance(3000) // the asking fails: the board is old
  // The board's last answer stays in place: both parts, with its steady marks, and nothing moves.
  expect(await marksOf(ui)).toBe('● ◐')
  expect((await ui.find({ type: 'Button', key: 'agents' }))?.props.label).toBe('◐ 2 agents working')
  await clock.advance(10000)
  expect(await marksOf(ui)).toBe('● ◐')
  await ui.unmount()
})

test('compact on VS Code: the marks step through the frames inside the bubbles', async ($, on) => {
  const { clock, world } = engine(on, 'three')

  world.band = 'compact'
  world.chips = IDLE_CHIPS
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  const marks = async () => (await ui.findAll({ type: 'Text' })).map(one => one.text).slice(0, 2).join(' ')

  expect(await marks()).toBe(MARKS(IDLE_FRAMES)[0])
  await clock.advance(700)
  expect(await marks()).toBe(MARKS(IDLE_FRAMES)[1])
  await clock.advance(700)
  expect(await marks()).toBe(MARKS(IDLE_FRAMES)[2])
  await ui.unmount()
})

// ---- The dashboard: three tiles, two bars and a gap line above the few agents. Every figure, word and cell count is
// ---- the router's; the tests check that the module draws them as they came.
const BUBBLE = '#8080802e'
const NO_LINE = '#00000000'
const SHADE_HEX = ['#8a8a8a', '#4ec9b0', '#4d9de0', '#d97757', '#b392f0', '#89d185', '#f14c4c']
const DASH = {
  tiles: [
    { value: 'est. +$0.31', label: 'saved', tone: 'good', arrow: '▲', arrow_tone: 'good' },
    { value: '3 agents', label: '1 working', tone: 'plain' },
    { value: 'est. -$0.12', label: 'above baseline', tone: 'bad', arrow: '▼', arrow_tone: 'bad' },
  ],
  cost: {
    title: 'Cost',
    pieces: [
      { cells: 7, shade: 0 },
      { cells: 5, shade: 5 },
      { cells: 2, shade: 6 },
    ],
    text: 'est. $0.30 of $0.61',
    key: [],
  },
  mix: {
    title: 'Models',
    pieces: [
      { cells: 4, shade: 1 },
      { cells: 6, shade: 2 },
      { cells: 3, shade: 3 },
      { cells: 1, shade: 4 },
    ],
    text: '',
    key: [
      { shade: 1, text: 'Family A · 4' },
      { shade: 2, text: 'Family B · 6' },
      { shade: 3, text: 'Family C · 3' },
    ],
  },
  gap: '1 agent has no estimate',
}
const withDash = (dash: unknown) => (board: Record<string, unknown>) => ({ ...board, dash })
const GOOD_DASH = withDash(DASH)
// What a bar draws: its pieces' Texts, found by the blank run and the background each carries.
type Found = { text?: string; props: Record<string, any> }
type Looker = { findAll: (q: { type: string; text?: string | RegExp }) => Promise<Found[]> }
const barOf = async (ui: Looker) =>
  (await ui.findAll({ type: 'Text' })).filter(one => one.props.backgroundColor !== undefined && /^ +$/.test(one.text ?? ''))
// The tile's own figure: the row's figure may have the same words (and is bold where its tone is good), but it comes first.
const tileValue = async (ui: Looker, text: string) => (await ui.findAll({ type: 'Text', text })).filter(one => one.props.bold === true).pop()

test('with a dashboard the board draws three tiles and no total line', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = GOOD_DASH
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const one = await tileValue(ui, 'est. +$0.31')
    const two = await tileValue(ui, '3 agents')
    const three = await tileValue(ui, 'est. -$0.12')

    expect([one?.props.color, one?.props.bold], surface).toEqual(['success', true])
    expect([two?.props.color, two?.props.bold], surface).toEqual(['inactive', true])
    expect([three?.props.color, three?.props.bold], surface).toEqual(['error', true])
    expect((await ui.find({ type: 'Text', text: '▲' }))?.props.color, surface).toBe('success')
    expect((await ui.find({ type: 'Text', text: '▼' }))?.props.color, surface).toBe('error')

    for (const label of ['saved', '1 working', 'above baseline']) {
      expect((await ui.find({ type: 'Text', text: label }))?.props.dimColor, `${surface}: ${label}`).toBe(true)
    }

    // The total line is gone (the tiles are the total); the few agents and the note stay.
    expect(await ui.find({ type: 'Text', text: 'Total · 3 agents, 1 working' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: '517,100' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: HEAD }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: NOTE }), surface).toBeDefined()
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('the tiles are filled rounded boxes with the bubbles\' own fill and no visible line, on every surface', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = GOOD_DASH
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const tiles = (await ui.findAll({ type: 'Box' })).filter(one => one.props.backgroundColor === BUBBLE)

    expect(tiles.length, surface).toBe(3)
    expect(tiles.every(one => one.props.borderStyle === 'round' && one.props.borderColor === NO_LINE), surface).toBe(true)
    expect(tiles.every(one => one.props.paddingLeft === 1 && one.props.paddingRight === 1), surface).toBe(true)
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a bar is one colored run of blanks per piece, with the router\'s cells and its shade\'s color; the key follows', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = GOOD_DASH
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const pieces = await barOf(ui)

    if (surface !== 'terminal') {
      // A surface with pictures draws each bar as one picture and no blocks (tests below look at the pictures).
      expect(pieces, surface).toEqual([])
      expect((await ui.findAll({ type: 'Svg' })).filter(one => one.props.height === 10).length, surface).toBe(2)
    }

    expect(surface === 'terminal' ? pieces.map(one => [one.text?.length, one.props.backgroundColor]) : [], surface).toEqual(surface !== 'terminal' ? [] : [
      [7, SHADE_HEX[0]],
      [5, SHADE_HEX[5]],
      [2, SHADE_HEX[6]],
      [4, SHADE_HEX[1]],
      [6, SHADE_HEX[2]],
      [3, SHADE_HEX[3]],
      [1, SHADE_HEX[4]],
    ])

    for (const text of ['Cost', 'est. $0.30 of $0.61', 'Models', 'Family A · 4', 'Family B · 6', 'Family C · 3']) {
      expect((await ui.find({ type: 'Text', text }))?.props.dimColor, `${surface}: ${text}`).toBe(true)
    }

    // The key's squares carry the shade's color; the cost bar has no key, the mix bar three items.
    const squares = await ui.findAll({ type: 'Text', text: '■' })

    expect(squares.map(one => one.props.color), surface).toEqual([SHADE_HEX[1], SHADE_HEX[2], SHADE_HEX[3]])

    // Wide: the title takes a 9-cell cell.
    expect((await ui.findAll({ type: 'Box' })).filter(one => one.props.width === 9).length, surface).toBe(2)
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a shade the module does not know is drawn as shade 0', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = withDash({
    ...DASH,
    cost: { ...DASH.cost, pieces: [{ cells: 3, shade: 9 }, { cells: 2, shade: -1 }, { cells: 4, shade: 2.5 }] },
    mix: null,
  })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await ui.press({ key: 'live' })
  expect((await barOf(ui)).map(one => [one.text?.length, one.props.backgroundColor])).toEqual([
    [3, SHADE_HEX[0]],
    [2, SHADE_HEX[0]],
    [4, SHADE_HEX[0]],
  ])
  await ui.unmount()
})

test('the gap line shows only when it has words; a null bar is not drawn', async ($, on) => {
  const { world } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  world.tweak = GOOD_DASH
  await $.command.run({ command: 'routing', args: 'live', ...TYPED })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  expect((await ui.find({ type: 'Text', text: DASH.gap }))?.props.dimColor).toBe(true)
  expect(await ui.find({ type: 'Text', text: 'Cost' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: 'Models' })).toBeDefined()

  world.tweak = withDash({ ...DASH, gap: '', cost: null })
  await ui.press({ key: 'live' }) // closes the board
  await ui.press({ key: 'live' }) // and opens it again, asking again

  expect(await ui.find({ type: 'Text', text: DASH.gap })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'Cost' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'est. $0.30 of $0.61' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'Models' })).toBeDefined()
  expect((await barOf(ui)).map(one => one.text?.length)).toEqual([4, 6, 3, 1])

  world.tweak = withDash({ ...DASH, mix: null })
  await ui.press({ key: 'live' })
  await ui.press({ key: 'live' })
  expect(await ui.find({ type: 'Text', text: 'Models' })).toBeUndefined()
  expect(await ui.findAll({ type: 'Text', text: '■' })).toEqual([])
  expect((await barOf(ui)).map(one => one.text?.length)).toEqual([7, 5, 2])
  await ui.unmount()
})

test('a stale board draws every piece in shade 0 and the tile values dim', async ($, on) => {
  const { world, clock } = engine(on, 'three')

  world.tweak = GOOD_DASH
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await ui.press({ key: 'live' })
  expect((await barOf(ui)).some(one => one.props.backgroundColor !== SHADE_HEX[0])).toBe(true)

  world.hasPython = false // the next asking fails: the last board stays, grey
  await $.command.run({ command: 'routing', args: 'live', ...TYPED })
  await clock.settle()

  expect(await ui.find({ type: 'Text', text: STALE })).toBeDefined()
  expect((await barOf(ui)).length).toBe(7)
  expect((await barOf(ui)).every(one => one.props.backgroundColor === SHADE_HEX[0])).toBe(true)

  const value = await tileValue(ui, 'est. +$0.31')

  expect([value?.props.color, value?.props.dimColor]).toEqual(['inactive', true])
  await ui.unmount()
})

test('without a dashboard the board is drawn as before: all rows and the total, no tile, no bar', async ($, on) => {
  engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })
    expect(await ui.find({ type: 'Text', text: 'Total · 3 agents, 1 working' }), surface).toBeDefined()
    expect((await ui.findAll({ type: 'Box' })).filter(one => one.props.backgroundColor !== undefined), surface).toEqual([])
    expect(await barOf(ui), surface).toEqual([])
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a dashboard that is not well formed is dropped and the rest of the board still draws', async ($, on) => {
  const { world } = engine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const bad = [
    { ...DASH, tiles: 'not a list' },
    { ...DASH, tiles: [{ value: 3, label: 'x', tone: 'plain' }] },
    { ...DASH, cost: { ...DASH.cost, pieces: [{ cells: -1, shade: 0 }] } },
    { ...DASH, cost: { ...DASH.cost, pieces: [{ cells: 2.5, shade: 0 }] } },
    { ...DASH, cost: { ...DASH.cost, pieces: [{ cells: Number.NaN, shade: 0 }] } },
    { ...DASH, cost: { ...DASH.cost, pieces: [{ cells: 120, shade: 0 }, { cells: 81, shade: 1 }] } },
    { ...DASH, mix: { ...DASH.mix, key: [{ shade: 1 }] } },
    { ...DASH, mix: { ...DASH.mix, pieces: 'x' } },
    'text',
  ]

  for (const dash of bad) {
    world.tweak = withDash(dash)

    const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

    await $.command.run({ command: 'routing', args: 'live', ...TYPED })
    // The old shape: the total line is drawn, no tile or bar.
    expect(await ui.find({ type: 'Text', text: 'Total · 3 agents, 1 working' }), JSON.stringify(dash)).toBeDefined()
    expect(await ui.find({ type: 'Text', text: '● Write the tests' }), JSON.stringify(dash)).toBeDefined()
    expect(await barOf(ui), JSON.stringify(dash)).toEqual([])
    expect((await ui.findAll({ type: 'Box' })).filter(one => one.props.backgroundColor !== undefined), JSON.stringify(dash)).toEqual([])
    await ui.unmount()
  }

  // A bar that is exactly 200 cells wide is well formed.
  world.tweak = withDash({ ...DASH, cost: { ...DASH.cost, pieces: [{ cells: 120, shade: 0 }, { cells: 80, shade: 1 }] } })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await $.command.run({ command: 'routing', args: 'live', ...TYPED })
  expect((await barOf(ui)).map(one => one.text?.length).slice(0, 2)).toEqual([120, 80])
  await ui.unmount()
})

test('a narrow row (under 60 columns) puts each bar under its title; a wide one beside it', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = GOOD_DASH
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await $.command.run({ command: 'routing', args: 'live', ...TYPED })

  for (const surface of SURFACES) {
    for (const [bodyColumns, isWide] of [
      [80, true],
      [60, true],
      [59, false],
      [50, false],
    ] as const) {
      const ui = await $.ui.mount({ ...BAND, surface, props: { ...BAND.props, bodyColumns } })
      const where = `${surface} at ${bodyColumns}`
      const boxes = await ui.findAll({ type: 'Box' })
      const stacked = boxes.filter(one => one.props.columnGap === 1 && one.props.flexDirection === 'column')

      // The same pieces and words either way; the 9-cell title cell is only where the bar is beside its title.
      expect((await barOf(ui)).map(one => one.text?.length), where).toEqual(surface === 'terminal' ? [7, 5, 2, 4, 6, 3, 1] : [])
      expect((await ui.findAll({ type: 'Svg' })).filter(one => one.props.height === 10).length, where).toBe(surface === 'terminal' ? 0 : 2)
      expect(await ui.find({ type: 'Text', text: 'est. $0.30 of $0.61' }), where).toBeDefined()
      expect(boxes.filter(one => one.props.width === 9).length, where).toBe(isWide ? 2 : 0)
      expect(stacked.length, where).toBe(isWide ? 0 : 2)
      await ui.unmount()
    }
  }
})

// ---- pictures (surfaces with an Svg element), the status column and the totals line ----

const WITH_PICTURES = ['desktop', 'vscode', 'mobile'] as const
const STATUS_COLUMNS = [
  { key: 'title', width: 28 },
  { key: 'model', width: 20, min_columns: 67 },
  { key: 'status', width: 12 },
]
const TOTALS = 'Today est. ₹780.04 · This month est. ₹5,361.85 (this folder)'
// The 'three' board as the new router words it: a state and a status on each row, a columns list with `status`, totals.
const newWords = (board: Record<string, any>) => ({
  ...board,
  columns: STATUS_COLUMNS,
  totals: TOTALS,
  rows: board.rows.map((one: Record<string, unknown>, at: number) => ({
    ...one,
    state: ['working', 'done', 'stopped'][at],
    status: ['Working', 'Done', 'Stopped'][at],
    status_tone: ['good', 'plain', 'bad'][at],
  })),
})
type Many = { findAll: (q: { type: string; text?: string | RegExp }) => Promise<{ type?: string; text?: string; props: Record<string, any> }[]> }
const pictures = async (ui: Many) => (await ui.findAll({ type: 'Svg' })).filter(one => one.props.source !== MARK)

test('art: the mark is the official one, the icons are plain documents and a bar is rounded and proportional', () => {
  expect(MARK.startsWith('<svg')).toBe(true)
  expect(MARK).toContain('aria-label="Lymbix.ai mark"')

  for (const name of ['spark', 'shield', 'flask', 'lock', 'figures', 'pause', 'starting', 'working', 'done', 'stopped']) {
    const one = icon(name)

    expect(one.startsWith('<svg'), name).toBe(true)
    expect(one, name).toContain('viewBox="0 0 16 16"')
    expect(one, name).not.toMatch(/<style|<script|<text|href|animate|url\(/)
  }

  expect(icon('')).toBe('')
  expect(icon('nothing')).toBe('')
  expect(icon('toString')).toBe('')

  const one = barSvg([{ cells: 3, shade: 0 }, { cells: 1, shade: 1 }], shade => (shade === 0 ? '#111111' : '#222222'))

  expect(one).toContain('width="220" height="10"')
  expect(one).toContain('rx="5"')
  expect(one).toContain('clip-path')
  expect(one).toContain('<rect x="0" y="0" width="165" height="10" fill="#111111"/>')
  expect(one).toContain('<rect x="165" y="0" width="55" height="10" fill="#222222"/>')
  expect(barSvg([], () => '#000')).toBe('')
  expect(barSvg([{ cells: 0, shade: 0 }], () => '#000')).toBe('')
})

test('bars are pictures on a surface that has them: 220 by 10, alt the title and its words; the blocks stay on the terminal', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = GOOD_DASH
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const bars = (await ui.findAll({ type: 'Svg' })).filter(one => one.props.height === 10)

    if (surface === 'terminal') {
      expect(bars, surface).toEqual([])
      expect((await barOf(ui)).length, surface).toBe(7)
    } else {
      expect(bars.map(one => [one.props.width, one.props.height, one.props.alt]), surface).toEqual([
        [220, 10, 'Cost: est. $0.30 of $0.61'],
        [220, 10, 'Models: Family A · 4, Family B · 6, Family C · 3'],
      ])
      expect(String(bars[0]?.props.source).startsWith('<svg'), surface).toBe(true)
      expect(await barOf(ui), surface).toEqual([])
      expect(await ui.find({ type: 'Text', text: 'est. $0.30 of $0.61' }), surface).toBeDefined() // the words stay
      expect((await ui.findAll({ type: 'Text', text: '■' })).length, surface).toBe(3) // the key stays
    }

    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a row icon replaces the text mark where the router names a state; otherwise the mark', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = newWords
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const icons = (await pictures(ui)).filter(one => one.props.width === 14)

    if (surface === 'terminal') {
      expect(icons, surface).toEqual([])
      expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeDefined()
    } else {
      expect(icons.map(one => [one.props.source, one.props.height]), surface).toEqual([
        [icon('working'), 14],
        [icon('done'), 14],
        [icon('stopped'), 14],
      ])
      expect(await ui.find({ type: 'Text', text: 'Write the tests' }), surface).toBeDefined()
      expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeUndefined()
    }

    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('a state the module has no icon for draws the text mark', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = board => ({ ...board, rows: (board.rows as Record<string, unknown>[]).map(one => ({ ...one, state: 'paused' })) })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await ui.press({ key: 'live' })
  expect((await pictures(ui)).filter(one => one.props.width === 14)).toEqual([])
  expect(await ui.find({ type: 'Text', text: '● Write the tests' })).toBeDefined()
  await ui.unmount()
})

test('the status column draws the status in the color of its tone on every surface; plain is dim', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = newWords
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const one = await ui.find({ type: 'Text', text: 'Working' })
    const two = await ui.find({ type: 'Text', text: 'Done' })
    const three = await ui.find({ type: 'Text', text: 'Stopped' })

    expect([one?.props.color, one?.props.dimColor], surface).toEqual(['success', undefined])
    expect([two?.props.color, two?.props.dimColor], surface).toEqual([undefined, true])
    expect([three?.props.color, three?.props.dimColor], surface).toEqual(['error', undefined])
    expect(await ui.find({ type: 'Text', text: 'est. +$0.10' }), surface).toBeUndefined() // no saved column was sent
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('the totals line is one dim line after the list and its earlier line and before the note, on every surface', async ($, on) => {
  const { world } = engine(on, 'loss')

  world.tweak = board => ({ ...board, totals: TOTALS })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const texts = (await ui.findAll({ type: 'Text' })).map(one => one.text)
    const at = texts.indexOf(TOTALS)

    expect(at, surface).toBeGreaterThan(-1)
    expect(at, surface).toBeGreaterThan(texts.indexOf('+2 earlier (in the total)'))
    expect(at, surface).toBeLessThan(texts.findIndex(one => one?.startsWith('est. = the same tokens')))
    expect((await ui.find({ type: 'Text', text: TOTALS }))?.props.dimColor, surface).toBe(true)
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('an old router (none of the new fields) draws the board as before, with only the mark added on a surface with pictures', async ($, on) => {
  engine(on, 'three')
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })
    expect(await ui.find({ type: 'Text', text: '● Write the tests' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: 'est. +$0.10' }), surface).toBeDefined()
    expect(await pictures(ui), surface).toEqual([])
    expect((await ui.findAll({ type: 'Svg' })).length, surface).toBe(surface === 'terminal' ? 0 : 1) // the mark
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('new fields of the wrong kind are dropped one by one and the row and the board stay', async ($, on) => {
  const { world } = engine(on, 'three')

  world.tweak = board => ({
    ...board,
    totals: 7,
    rows: (board.rows as Record<string, unknown>[]).map((one, at) =>
      at === 0
        ? { ...one, state: 5, status: 'Working', status_tone: 'good' }
        : at === 1
          ? { ...one, state: 'done', status: 9, status_tone: 'good' }
          : { ...one, state: 'done', status: 'Stopped', status_tone: 'blue' },
    ),
    columns: STATUS_COLUMNS,
  })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await ui.press({ key: 'live' })
  expect(await ui.find({ type: 'Text', text: '● Write the tests' })).toBeDefined() // its state was dropped: the mark
  expect((await ui.find({ type: 'Text', text: 'Working' }))?.props.color).toBe('success') // its status stayed
  expect(await ui.find({ type: 'Text', text: 'Find the login code' })).toBeDefined() // its picture stayed
  expect((await pictures(ui)).filter(one => one.props.width === 14).length).toBe(2)
  expect((await ui.find({ type: 'Text', text: 'Stopped' }))?.props.dimColor).toBe(true) // its tone was dropped: plain
  expect(await ui.find({ type: 'Text', text: '7' })).toBeUndefined() // the totals were dropped
  expect(await ui.find({ type: 'Text', text: NOTE })).toBeDefined()
  await ui.unmount()
})

// ---- the `row` form (band `row`): one horizontal row, its choices in place, and its two drawers ----

const ABOUT_ROW = [
  { label: 'What you get.', text: 'Agents run on a model that fits the task.', icon: 'spark' },
  { label: 'Safe.', text: 'Your main chat is never changed.', icon: 'shield' },
  { label: 'Honest.', text: 'Every figure is an estimate.', icon: 'figures' },
  { label: 'Yours.', text: 'Switch it off in the list at any time.', icon: 'pause' },
]
const CURRENCY_ROW = {
  value: 'auto',
  shown: 'INR',
  symbol: '₹',
  rate: 92.5,
  as_of: '2026-12-01',
  detected: 'INR',
  stale: false,
  note: 'US$1 = INR 92.50',
  choices: [
    { value: 'auto', label: 'Automatic (₹ INR)' },
    { value: 'AED', label: 'UAE dirham (AED)' },
  ],
}
const GOOD_FIGURE = { text: '34% saved', tone: 'good', arrow: '▲', arrow_tone: 'good', detail: 'est. ₹17,091.50', estimate: true }
const ACTIVITY = { text: '2 agents working', tone: 'good' }

// What the row draws, as a list in drawing order: pictures by their alt, buttons by key, the rest by words.
type Walker = {
  findAll: (q: { type?: string }) => Promise<{ type: string; text?: string; key?: string; props: Record<string, any> }[]>
}
const walk = async (ui: Walker) =>
  (await ui.findAll({})).flatMap(one =>
    one.type === 'Svg'
      ? [`svg:${one.props.alt}`]
      : one.type === 'Button'
        ? [`button:${one.props.key ?? one.key}`]
        : one.type === 'Select'
          ? [`select:${one.props.key ?? one.key}`]
          : one.type === 'Input'
            ? [`input:${one.props.key ?? one.key}`]
          : one.type === 'Link'
            ? ['link']
            : one.type === 'Text' && one.text !== undefined && one.text !== ''
              ? [`text:${one.text}`]
              : [],
  )

const rowEngine = (on: On, scene: keyof typeof SCENES = 'none') => {
  const made = engine(on, scene)

  made.world.band = 'row'
  made.world.newWords = true
  made.world.routingExtra = { activity: ACTIVITY, figure: GOOD_FIGURE, about: ABOUT_ROW, about_note: 'Nothing leaves your machine.', currency: CURRENCY_ROW }

  return made
}

test('row form: the left group and the right group, in order, on VS Code; none of the older row\'s parts', async ($, on) => {
  rowEngine(on)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await walk(ui)).toEqual([
    'svg:Lymbix',
    'text:Lymbix',
    'text:·',
    'svg:Mode',
    'button:mode',
    'text:·',
    'text:2 agents working',
    'text:34% saved',
    'text:▲',
    'svg:est. ₹17,091.50',
    'text:|',
    'button:help',
    'svg:Live',
    'button:live',
    'button:close',
  ])
  expect((await ui.find({ type: 'Button', key: 'mode' }))?.text).toBe('On ▾')

  // the left group is one row: the dots, the switch and the activity are its direct children, not boxes of their own
  const left = (await ui.findAll({ type: 'Box' })).filter(one => one.props.flexWrap === 'nowrap' && one.props.alignItems === 'center' && one.props.columnGap === 1)[0]

  expect(left).toBeDefined()
  expect(await ui.find({ type: 'Select' })).toBeUndefined()
  expect(await ui.find({ type: 'Link' })).toBeUndefined()
  await ui.unmount()
})

test('row form: every surface draws the same buttons; pictures only where the surface has them; the detail is text off VS Code', async ($, on) => {
  rowEngine(on)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const list = await walk(ui)

    expect(list.filter(one => one.startsWith('button:')), surface).toEqual(['button:mode', 'button:help', 'button:live', 'button:close'])
    expect(list.filter(one => one.startsWith('svg:')).length, surface).toBe(surface === 'terminal' ? 0 : surface === 'vscode' ? 4 : 3)
    expect(list.includes('text:est. ₹17,091.50'), surface).toBe(surface !== 'vscode')
    expect((await ui.find({ type: 'Text', text: 'est. ₹17,091.50' }))?.props.dimColor, surface).toBe(surface === 'vscode' ? undefined : true)
    expect(list.slice(list.indexOf('text:34% saved'), list.indexOf('text:34% saved') + 2), surface).toEqual(['text:34% saved', 'text:▲'])
    expect(list.indexOf('text:|'), surface).toBeGreaterThan(list.indexOf('text:▲'))

    const figure = await ui.find({ type: 'Text', text: '34% saved' })

    expect([figure?.props.color, figure?.props.bold], surface).toEqual(['success', true])
    expect((await ui.find({ type: 'Text', text: '2 agents working' }))?.props.color, surface).toBe('success')
    expect((await ui.find({ type: 'Button', key: 'close' }))?.props.role, surface).toBe('dismiss')
    await ui.unmount()
  }
})

test('row form: the choices open in place, a pick switches and closes them, the current one just closes them', async ($, on) => {
  const { calls, clock } = rowEngine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    const before = calls.filter(c => c[0] === 'routing').length

    await ui.press({ key: 'mode' })

    const one = await ui.find({ type: 'Button', key: 'mode-on' })
    const two = await ui.find({ type: 'Button', key: 'mode-off' })

    expect([one?.text, one?.props.variant, one?.props.plain, one?.props.dimColor], surface).toEqual(['On (agents only)', 'primary', undefined, undefined])
    expect([two?.text, two?.props.variant, two?.props.plain, two?.props.dimColor], surface).toEqual(['Off', undefined, true, true])
    expect(await ui.find({ type: 'Button', key: 'mode' }), surface).toBeUndefined()

    const list = await walk(ui)

    expect(list.indexOf('button:mode-on'), surface).toBeGreaterThan(list.indexOf('text:·'))
    expect(list.indexOf('button:mode-off'), surface).toBeLessThan(list.indexOf('text:2 agents working'))

    await ui.press({ key: 'mode-on' }) // the current one: closes, asks nothing
    await clock.settle()
    expect((await ui.find({ type: 'Button', key: 'mode' }))?.text, surface).toBe('On ▾')
    expect(calls.filter(c => c[0] === 'routing').length, surface).toBe(before)

    await ui.press({ key: 'mode' })
    await ui.press({ key: 'mode-off' })
    await clock.settle()
    expect((await ui.find({ type: 'Button', key: 'mode' }))?.text, surface).toBe('Off ▾')
    expect(await ui.find({ type: 'Button', key: 'mode-off' }), surface).toBeUndefined()
    expect(calls.filter(c => c[0] === 'routing').pop()?.slice(0, 3), surface).toEqual(['routing', 'off', '--json'])

    if (surface !== 'terminal') {
      expect((await walk(ui)).includes('svg:Mode'), surface).toBe(true)
    }

    await ui.press({ key: 'mode' })
    await ui.press({ key: 'mode-on' })
    await clock.settle()
    expect((await ui.find({ type: 'Button', key: 'mode' }))?.text, surface).toBe('On ▾')
    await ui.unmount()
  }
})

test('row form: the figure is the board\'s ticker, else the row\'s figure, else nothing; 0% saved is plain', async ($, on) => {
  const { world, clock } = rowEngine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  // the board's own ticker first
  expect((await ui.find({ type: 'Text', text: 'est. +$0.31' }))?.props.color).toBe('success')
  expect(await ui.find({ type: 'Text', text: '34% saved' })).toBeUndefined()

  // an old board (the next call fails): the row's figure
  world.hasPython = false
  await $.command.run({ command: 'routing', args: 'live', ...TYPED })
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: '34% saved' })).toBeDefined()
  expect((await ui.findAll({ type: 'Text', text: 'est. +$0.31' })).filter(one => one.props.color === 'success')).toEqual([])
  world.hasPython = true

  // nothing sent
  world.scene = 'none'
  world.routingExtra = { ...world.routingExtra, figure: null }
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: /saved|est\./ })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: '|' })).toBeDefined()

  // 0% saved: plain, not bold, no color
  world.routingExtra = { ...world.routingExtra, figure: { text: '0% saved', tone: 'plain', arrow: '', arrow_tone: 'plain', estimate: false } }
  await $.turn.complete(TURN_END)
  await clock.settle()

  const nothing = await ui.find({ type: 'Text', text: '0% saved' })

  expect([nothing?.props.color, nothing?.props.bold]).toEqual([undefined, false])
  await ui.unmount()
})

test('row form: help and live are plain while closed (live a normal button) and primary while open', async ($, on) => {
  rowEngine(on)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const look = async (key: string) => {
      const one = await ui.find({ type: 'Button', key })

      return [one?.text, one?.props.variant, one?.props.plain, one?.props.dimColor]
    }

    expect(await look('help'), surface).toEqual(['What is this?', undefined, true, true])
    expect(await look('live'), surface).toEqual(['Live', undefined, undefined, true])
    expect((await ui.find({ type: 'Button', key: 'mode' }))?.props.dimColor, surface).toBe(true)
    expect((await ui.find({ type: 'Button', key: 'mode' }))?.props.plain, surface).toBe(true)
    expect([(await ui.find({ type: 'Button', key: 'close' }))?.props.dimColor, (await ui.find({ type: 'Button', key: 'close' }))?.props.role], surface).toEqual([true, 'dismiss'])
    await ui.press({ key: 'help' })
    expect(await look('help'), surface).toEqual(['Hide', 'primary', undefined, undefined])
    expect(await look('live'), surface).toEqual(['Live', undefined, undefined, true])
    await ui.press({ key: 'live' })
    expect(await look('help'), surface).toEqual(['What is this?', undefined, true, true])
    expect(await look('live'), surface).toEqual(['Hide live', 'primary', undefined, undefined])
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('row form: Close shuts the choices first, then a drawer, then hides the row; Show (and /routing) brings it back', async ($, on) => {
  const { clock } = rowEngine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    // choices and a drawer: the choices close, the drawer stays
    await ui.press({ key: 'help' })
    await ui.press({ key: 'mode' })
    await ui.press({ key: 'close' })
    expect(await ui.find({ type: 'Button', key: 'mode-on' }), surface).toBeUndefined()
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('Hide')
    await ui.press({ key: 'close' }) // the drawer
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?')
    expect(await ui.find({ type: 'Button', key: 'close' }), surface).toBeDefined()

    // the choices alone
    await ui.press({ key: 'mode' })
    await ui.press({ key: 'close' })
    expect((await ui.find({ type: 'Button', key: 'mode' }))?.text, surface).toBe('On ▾')

    // nothing open: the row hides
    await ui.press({ key: 'close' })
    await clock.settle()
    expect(await ui.find({ type: 'Button', key: 'help' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: 'Lymbix-AI is hidden' }), surface).toBeDefined()
    expect((await ui.find({ type: 'Button', key: 'show' }))?.text, surface).toBe('Show')
    expect((await walk(ui)).filter(one => one.startsWith('svg:')).length, surface).toBe(surface === 'terminal' ? 0 : 1)

    await ui.press({ key: 'show' })
    await clock.settle()
    expect(await ui.find({ type: 'Button', key: 'help' }), surface).toBeDefined()

    await ui.press({ key: 'close' })
    await $.command.run({ command: 'routing', args: '', ...TYPED }) // the command brings it back too
    await clock.settle()
    expect(await ui.find({ type: 'Button', key: 'help' }), surface).toBeDefined()
    await ui.unmount()
  }
})

test('row form, Live: a hairline, the head, three equal tiles (a picture on VS Code), the bars, the rows, the totals, the note', async ($, on) => {
  const { world } = rowEngine(on, 'three')

  world.tweak = board => ({ ...withDash(DASH)(board), totals: TOTALS, more: '+2 earlier (in the total)' })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const hairlines = (await ui.findAll({ type: 'Box' })).filter(one => one.props.height === 0.06)

    expect(hairlines.map(one => [one.props.width, one.props.backgroundColor]), surface).toEqual([['100%', 'promptBorder']])

    const cards = (await ui.findAll({ type: 'Box' })).filter(one => one.props.borderColor === '#80808040')

    expect(cards.length, surface).toBe(3)
    expect(cards.every(one => one.props.flexGrow === 1 && one.props.width === 12 && one.props.minWidth === 10 && one.props.backgroundColor === 'background' && one.props.borderStyle === 'round'), surface).toBe(true)

    // the tiles' row does not wrap; each bar is one row: a title of width 5, the bar (160 by 8), then words or key
    expect((await ui.findAll({ type: 'Box' })).filter(one => one.props.flexWrap === 'nowrap' && one.props.columnGap === 1 && one.props.justifyContent === undefined && one.props.alignItems === undefined).length, surface).toBeGreaterThanOrEqual(1)

    const barRows = (await ui.findAll({ type: 'Box' })).filter(one => one.props.width === 5)

    expect(barRows.length, surface).toBe(2)

    if (surface !== 'terminal') {
      const drawn = (await ui.findAll({ type: 'Svg' })).filter(one => one.props.height === 8)

      expect(drawn.map(one => [one.props.width, one.props.height]), surface).toEqual([[160, 8], [160, 8]])
    }

    const list = await walk(ui)
    const at = (word: string) => list.findIndex(one => one.includes(word))
    const tile = DASH.tiles[0]

    if (surface === 'vscode') {
      const pic = (await ui.findAll({ type: 'Svg' })).find(one => one.props.alt === (tile?.arrow ? `${tile.value} ${tile.arrow}` : tile?.value))

      expect([pic?.props.height, String(pic?.props.source).includes('font-size="15"')], surface).toEqual([20, true])
      expect(String(pic?.props.source).includes('light-dark(#0E8A6B, #19C37D)'), surface).toBe(true)
    } else {
      expect((await ui.find({ type: 'Text', text: tile?.value }))?.props.bold, surface).toBe(true)
    }

    // head, tiles, bars, gap, rows, earlier, totals, note
    const order = [HEAD, 'est. = the same tokens', 'est. $0.30 of $0.61', 'Write the tests', 'Today est.'].map(at)

    // no "+N earlier" line in this form; the totals (left) and the note (right) are one footer line
    expect(at('+2 earlier'), surface).toBe(-1)

    const footer = (await ui.findAll({ type: 'Box' })).filter(one => one.props.justifyContent === 'space-between' && one.props.flexWrap === 'wrap' && one.props.columnGap === 2)
    const last = footer[footer.length - 1]

    expect(last, surface).toBeDefined()
    expect(order[1]! - order[0]!, surface).toBe(1) // the note stands right after the head, on the head line
    expect(list.slice(order[4]!, order[4]! + 2), surface).toEqual([expect.stringContaining('Today est.'), 'button:report']) // the footer: totals, report
    expect((await ui.find({ type: 'Text', text: TOTALS }))?.props.dimColor, surface).toBe(true)
    expect((await ui.find({ type: 'Text', text: NOTE }))?.props.dimColor, surface).toBe(true)
    expect(cards.every(one => one.props.paddingTop === 0.1 && one.props.paddingBottom === 0.1), surface).toBe(true)

    expect(order.every(one => one > -1), surface).toBe(true)
    expect([...order].sort((a, b) => a - b), surface).toEqual(order)
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('row form, What is this?: a hairline, a grid of four sections in two columns, the note, the currency and the link', async ($, on) => {
  rowEngine(on)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'help' })

    const boxes = await ui.findAll({ type: 'Box' })
    const cells = boxes.filter(one => one.props.width === '48%')

    const grid = boxes.filter(one => one.props.rowGap === 0.3)

    expect(cells.length, surface).toBe(4)
    expect(cells.every(one => one.props.minWidth === 26 && one.props.flexDirection === 'column'), surface).toBe(true)
    expect(grid.map(one => [one.props.columnGap, one.props.flexWrap]), surface).toEqual([[2, 'wrap']])
    expect(boxes.filter(one => one.props.columnGap === 1 && one.props.flexWrap === 'nowrap' && one.props.alignItems === 'center').length >= 4, surface).toBe(true)
    expect(boxes.filter(one => one.props.height === 0.06).length, surface).toBe(1)
    expect(boxes.filter(one => one.props.justifyContent === 'space-between').length, surface).toBe(2) // the row and the settings row
    expect((await ui.find({ type: 'Text', text: 'What you get.' }))?.props.bold, surface).toBe(true)
    expect((await ui.find({ type: 'Text', text: 'Agents run on a model that fits the task.' }))?.props.dimColor, surface).toBe(true)
    expect((await ui.find({ type: 'Text', text: 'Nothing leaves your machine.' }))?.props.dimColor, surface).toBe(true)

    const list = await walk(ui)

    expect(list[list.length - 1], surface).toBe('link')
    expect(list.indexOf('text:Nothing leaves your machine.'), surface).toBeGreaterThan(list.indexOf('text:Yours.'))

    if (surface === 'mobile') {
      expect(await ui.find({ type: 'Select', key: 'currency' }), surface).toBeUndefined()
    } else {
      expect((await ui.find({ type: 'Select', key: 'currency' }))?.props.value, surface).toBe('auto')
      expect(list.indexOf('select:currency'), surface).toBeLessThan(list.indexOf('link'))
    }

    if (surface === 'terminal') {
      expect(list.filter(one => one.startsWith('svg:')), surface).toEqual([])
    } else {
      expect(list.filter(one => one.startsWith('svg:')).slice(-4), surface).toEqual(['svg:What you get.', 'svg:Safe.', 'svg:Honest.', 'svg:Yours.'])
    }

    await ui.press({ key: 'help' })
    await ui.unmount()
  }
})

test('row form: a router that sends none of the new fields still draws the row, its explainer and its board', async ($, on) => {
  const { world } = engine(on, 'three')

  world.band = 'row'
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Button', key: 'mode' }))?.text, surface).toBe('On ▾')
    expect(await ui.find({ type: 'Text', text: 'Lymbix' }), surface).toBeDefined()
    await ui.press({ key: 'help' })
    expect((await ui.find({ type: 'Text', text: EXPLAIN[0] }))?.props.dimColor, surface).toBe(true)
    expect((await ui.find({ type: 'Link' }))?.props.href, surface).toBe(HOME)
    await ui.press({ key: 'live' })
    expect(await ui.find({ type: 'Text', text: HEAD }), surface).toBeDefined()
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('row form: where the switch cannot act the router\'s words stand and there is no control', async ($, on) => {
  const { world } = rowEngine(on)

  world.routingExtra = { ...world.routingExtra, can_switch: false, why: 'Run `share` to update it.' }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await ui.find({ type: 'Button', key: 'mode' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: 'Lymbix: On. Run `share` to update it.' })).toBeDefined()
  await ui.unmount()
})

test('row form: malformed new fields are dropped one by one', async ($, on) => {
  const { world } = rowEngine(on)

  world.routingExtra = { ...world.routingExtra, activity: { text: 5 }, figure: 'x', about_note: 4 }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  expect(await ui.find({ type: 'Text', text: '2 agents working' })).toBeUndefined()
  expect(await ui.find({ type: 'Text', text: /saved/ })).toBeUndefined()
  expect(await ui.find({ type: 'Button', key: 'help' })).toBeDefined()
  await ui.press({ key: 'help' })
  expect(await ui.find({ type: 'Text', text: 'What you get.' })).toBeDefined()
  expect(await ui.find({ type: 'Text', text: '4' })).toBeUndefined()
  await ui.unmount()
})

test('art: the pulse icon, a words picture and a headline picture', () => {
  expect(icon('pulse').startsWith('<svg')).toBe(true)
  expect(icon('pulse')).toContain('#0E9A75')

  const one = words('est. ₹17,091.50')

  expect(wordsWidth('est. ₹17,091.50')).toBe(Math.round(15 * 7.25 + 2))
  expect(one).toContain('font-family="ui-monospace, SFMono-Regular, Menlo, monospace"')
  expect(one).toContain('font-size="12"')
  expect(one).toContain('fill="currentColor" fill-opacity="0.75"')
  expect(one).toContain('stroke-dasharray')
  expect(one).toContain('height="16"')
  expect(words('a < b & c')).toContain('a &lt; b &amp; c')
  expect(headline('34% saved ▲', 'good')).toContain('light-dark(#0E8A6B, #19C37D)')
  expect(headline('0% saved', 'plain')).toContain('fill="currentColor"')
  expect(headline('0% saved', 'plain')).toContain('height="24"')
  expect(headline('0% saved', 'plain')).not.toContain('font-family')
  expect(headline('', 'plain')).toContain('width="8"')
})

// ---- the plan's fee field, the rate note's new place, the value line and the report button ----

const PLAN = {
  name: 'Max 20x',
  name_from: 'config',
  fee: 23999,
  currency: 'INR',
  is_set: true,
  fee_text: '₹23,999.00',
  cycle_day: 1,
  label: 'Plan fee:',
  placeholder: 'Type your monthly fee',
  save: 'Save',
  ask: '',
}
const VALUE = 'This plan month: paid ₹23,999.00 · work est. ₹4,10,220.50 · Lymbix-AI added est. ₹17,091.23'
const RATE_NOTE = 'US$1 = INR 92.50'
const NOTE_TEXT = 'Nothing leaves your machine.'

test('settings row: the currency list, the fee field, then the link; the rate note ends the note line; no field on a phone', async ($, on) => {
  const { world } = rowEngine(on)

  world.routingExtra = { ...world.routingExtra, plan: PLAN }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'help' })

    const list = await walk(ui)
    const tail = list.slice(list.indexOf(`text:${NOTE_TEXT}`))

    expect(tail, surface).toEqual(
      surface === 'mobile'
        ? [`text:${NOTE_TEXT}`, 'link']
        : [`text:${NOTE_TEXT}`, `text:${RATE_NOTE}`, 'select:currency', 'input:fee', 'link'],
    )

    const field = await ui.find({ type: 'Input', key: 'fee' })

    if (surface === 'mobile') {
      expect(field, surface).toBeUndefined()
    } else {
      expect([field?.props.label, field?.props.placeholder, field?.props.value, field?.props.submitLabel], surface).toEqual([
        'Plan fee:',
        'Type your monthly fee',
        '23999',
        'Save',
      ])
      expect((await ui.find({ type: 'Text', text: RATE_NOTE }))?.props.dimColor, surface).toBe(true)
    }

    await ui.press({ key: 'help' })
    await ui.unmount()
  }
})

test('settings row: without a plan the field is not drawn; a fee not set is empty, a fee with a fraction stays; no note, the rate note stands alone', async ($, on) => {
  const { world, clock } = rowEngine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await ui.press({ key: 'help' })
  expect((await walk(ui)).slice(-2)).toEqual(['select:currency', 'link'])
  expect(await ui.find({ type: 'Input' })).toBeUndefined()

  world.routingExtra = { ...world.routingExtra, plan: { ...PLAN, is_set: false, fee: 0, ask: 'Type it once.' }, about_note: '' }
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect((await ui.find({ type: 'Input', key: 'fee' }))?.props.value).toBe('')
  expect(await ui.find({ type: 'Text', text: 'Type it once.' })).toBeUndefined() // nothing more is drawn for it
  expect(await ui.find({ type: 'Text', text: RATE_NOTE })).toBeDefined() // on a line of its own

  world.routingExtra = { ...world.routingExtra, plan: { ...PLAN, fee: 1500.5 } }
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect((await ui.find({ type: 'Input', key: 'fee' }))?.props.value).toBe('1500.5')
  await ui.unmount()
})

test('fee submit: asks `plan <fee> --json`, toasts, draws again; empty and unchanged values ask nothing; a refused fee toasts why', async ($, on) => {
  const { calls, toasts, world, clock } = rowEngine(on)

  world.routingExtra = { ...world.routingExtra, plan: PLAN }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  const plans = () => calls.filter(c => c[0] === 'plan')

  await ui.press({ key: 'help' })
  await ui.input({ key: 'fee', text: '' })
  await ui.input({ key: 'fee', text: '   ' })
  await ui.input({ key: 'fee', text: '23999' }) // the one shown
  await clock.settle()
  expect(plans()).toEqual([])

  const before = calls.filter(c => c[0] === 'live').length

  await ui.input({ key: 'fee', text: '25000' })
  await clock.settle()
  expect(plans()).toEqual([['plan', '25000', '--json']])
  expect(toasts).toEqual(['Plan fee kept.'])
  expect(calls.filter(c => c[0] === 'live').length).toBeGreaterThan(before) // the row asked again

  world.feeAnswer = { ok: false, said: '', problem: 'That is not a fee.' }
  await ui.input({ key: 'fee', text: 'lots' })
  await clock.settle()
  expect(plans().pop()).toEqual(['plan', 'lots', '--json'])
  expect(toasts.pop()).toBe('That is not a fee.')
  expect((await ui.find({ type: 'Input', key: 'fee' }))?.props.value).toBe('23999') // the old value stays
  await ui.unmount()
})

test('footer: the value line at the left (else the totals), the report button at the right; the note is on the head line', async ($, on) => {
  const { world } = rowEngine(on, 'three')

  world.tweak = board => ({ ...withDash(DASH)(board), totals: TOTALS, value: VALUE })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })

    const list = await walk(ui)
    const at = (word: string) => list.findIndex(one => one.includes(word))
    const button = await ui.find({ type: 'Button', key: 'report' })

    expect([button?.text, button?.props.dimColor], surface).toEqual(['My report', true])
    expect(list.slice(at(VALUE), at(VALUE) + 2), surface).toEqual([`text:${VALUE}`, 'button:report'])
    expect(list.slice(at(HEAD), at(HEAD) + 2), surface).toEqual([`text:${HEAD}`, `text:${NOTE}`]) // the note is on the head line
    expect(list.filter(one => one === `text:${NOTE}`).length, surface).toBe(1)
    expect(at(TOTALS), surface).toBe(-1) // the value line takes the totals' place
    await ui.press({ key: 'live' })
    await ui.unmount()
  }

  world.tweak = board => ({ ...withDash(DASH)(board), totals: TOTALS, value: '' })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await $.command.run({ command: 'routing', args: 'live', ...TYPED })
  expect((await walk(ui)).some(one => one.includes(TOTALS))).toBe(true)
  await ui.unmount()
})

test('report: runs `value --html --open --json` with the plan windows when the engine has them, toasts, and a second press waits', async ($, on) => {
  const { calls, toasts, world, clock } = rowEngine(on, 'three')

  world.tweak = board => ({ ...withDash(DASH)(board), value: VALUE })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await ui.press({ key: 'live' })

  // no windows
  await ui.press({ key: 'report' })
  await clock.settle()
  expect(calls.filter(c => c[0] === 'value')).toEqual([['value', '--html', '--open', '--json']])
  expect(toasts.pop()).toBe('Your report is open.')

  // the engine has both windows
  world.limits = [
    { kind: 'five_hour', percentUsed: 12, resetsAt: '2026-12-02T15:00:00Z' },
    { kind: 'seven_day', percentUsed: 41.5, resetsAt: '2026-12-07T00:00:00Z' },
  ]
  await ui.press({ key: 'report' })
  await clock.settle()
  expect(calls.filter(c => c[0] === 'value').pop()).toEqual([
    'value', '--html', '--open', '--json',
    '--week-used', '41.5', '--week-resets', '2026-12-07T00:00:00Z',
    '--five-hour-used', '12', '--five-hour-resets', '2026-12-02T15:00:00Z',
  ])
  toasts.length = 0

  // a problem is toasted; a press while one is running does nothing
  world.valueAnswer = { ok: false, said: '', problem: 'The report could not be opened.' }
  world.valueMs = 500

  const count = calls.filter(c => c[0] === 'value').length

  const presses = [ui.press({ key: 'report' }), ui.press({ key: 'report' })]

  await clock.settle()
  await clock.advance(600)
  await Promise.all(presses)
  await clock.settle()
  expect(calls.filter(c => c[0] === 'value').length).toBe(count + 1)
  expect(toasts).toEqual(['The report could not be opened.'])
  await ui.unmount()
})

test('an older router (no plan, no value, no report): the row draws as in 0.15.0', async ($, on) => {
  const { world } = rowEngine(on, 'three')

  world.newWords = false
  world.routingExtra = { ...world.routingExtra }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'help' })
    expect(await ui.find({ type: 'Input' }), surface).toBeUndefined()
    await ui.press({ key: 'live' })
    expect(await ui.find({ type: 'Button', key: 'report' }), surface).toBeUndefined()
    await ui.press({ key: 'live' })
    await ui.unmount()
  }
})

test('malformed plan, value and report are dropped one by one', async ($, on) => {
  const { world } = rowEngine(on, 'three')

  world.routingExtra = { ...world.routingExtra, plan: { ...PLAN, fee: 'many' } }
  world.tweak = board => ({ ...withDash(DASH)(board), value: 7, totals: TOTALS })
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await ui.press({ key: 'help' })
  expect(await ui.find({ type: 'Input' })).toBeUndefined() // the plan alone is gone
  expect(await ui.find({ type: 'Text', text: NOTE_TEXT })).toBeDefined()
  expect((await ui.find({ type: 'Select', key: 'currency' }))?.props.value).toBe('auto')
  await ui.press({ key: 'live' })
  expect(await ui.find({ type: 'Text', text: TOTALS })).toBeDefined() // `value` dropped: the totals stand
  expect(await ui.find({ type: 'Text', text: /^7$/ })).toBeUndefined()
  await ui.unmount()
})

// ---- the Memory section: a drawer of its own, opened from the footer of the Live drawer ----

const MEMORY = {
  state: 'on',
  title: 'Memory',
  status: 'On',
  switch: { to: 'off', label: 'Turn off', command: 'memory off' },
  command: { on: 'memory on', off: 'memory off' },
  button: 'Memory',
  back: 'Back to Live',
  tiles: [
    { key: 'saved', label: 'Saved', value: '48', note: 'exchanges in 6 topics' },
    { key: 'kept', label: 'Kept', value: '2', note: 'compactions' },
    { key: 'put_back', label: 'Put back', value: '3', note: 'about 700 tokens' },
  ],
  whole_vs_piece: {
    whole: { label: 'Whole saved conversation', tokens_est: 31000, text: 'about 31,000 tokens (an estimate)' },
    piece: { label: 'Piece put back, on average', tokens_est: 700, text: 'about 700 tokens (an estimate)' },
    method: 'characters / 4, an estimate',
    note: 'Two sizes on one scale.',
  },
  bars: [
    { key: 'whole', label: 'Whole saved conversation', text: 'about 31,000 tokens (an estimate)', pieces: [{ cells: 100, shade: 0 }] },
    {
      key: 'piece',
      label: 'Piece put back, on average',
      text: 'about 700 tokens (an estimate)',
      pieces: [
        { cells: 2, shade: 1 },
        { cells: 98, shade: 7 },
      ],
    },
  ],
  lines: ['Saved on this computer: 48 exchanges in 6 topics (about 31,000 tokens of conversation).', 'Nothing is sent anywhere.'],
  path: '/m/master.md',
  path_text: 'Index file: /m/master.md',
}
const MEMORY_ZERO = {
  ...MEMORY,
  tiles: [
    { key: 'saved', label: 'Saved', value: '0', note: 'exchanges in 0 topics' },
    { key: 'kept', label: 'Kept', value: '0', note: 'compactions' },
    { key: 'put_back', label: 'Put back', value: '0', note: 'not used yet' },
  ],
  bars: [],
  lines: ['Not used yet: it only steps in after a compaction, a /clear or a new session.', 'Nothing is sent anywhere.'],
  path: '',
  path_text: 'Index file: not built yet.',
}
const withMemory = (memory: unknown) => (board: Record<string, unknown>) => ({ ...withDash(DASH)(board), memory })

test('memory: the footer of the Live drawer has a Memory button only where the router sent the section', async ($, on) => {
  const { world } = rowEngine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    world.tweak = withMemory(MEMORY)

    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })
    expect((await ui.find({ type: 'Button', key: 'memory' }))?.text, surface).toBe('Memory')
    expect(await ui.find({ type: 'Button', key: 'report' }), surface).toBeDefined()
    await ui.press({ key: 'close' })
    await ui.unmount()
  }

  world.tweak = withDash(DASH)

  const old = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await old.press({ key: 'live' })
  expect(await old.find({ type: 'Button', key: 'memory' })).toBeUndefined()
  await old.unmount()
})

test('memory: the drawer shows the name, the switch, three tiles, two bars on one scale and the lines; no money, no saved-tokens words', async ($, on) => {
  const { world, clock } = rowEngine(on, 'three')

  world.tweak = withMemory(MEMORY)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'live' })
    await ui.press({ key: 'memory' })
    await clock.settle()

    const list = await walk(ui)
    const texts = list.filter(one => one.startsWith('text:')).map(one => one.slice(5))

    expect(texts, surface).toEqual(expect.arrayContaining(['Memory', 'On', 'Saved', 'Kept', 'Put back', 'exchanges in 6 topics', 'compactions', 'about 700 tokens']))
    expect(texts, surface).toContain('about 31,000 tokens (an estimate)')
    expect(texts, surface).toContain('about 700 tokens (an estimate)')
    expect(texts, surface).toContain('Index file: /m/master.md')
    // the row's own figure (`est. +$0.31`) is the router's estimate of the agents, not part of this section
    expect(texts.filter(one => !one.startsWith('est.') && /\$|USD|tokens saved|saved tokens/i.test(one)), surface).toEqual([])
    expect(await ui.find({ type: 'Button', key: 'memory-switch' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Button', key: 'memory-back' }), surface).toBeDefined()
    // the Live drawer is not drawn under it: the row never holds both
    expect(await ui.find({ type: 'Button', key: 'report' }), surface).toBeUndefined()

    if (surface === 'terminal') {
      expect(list.filter(one => one.startsWith('svg:')).some(one => one.includes('Whole saved')), surface).toBe(false)
    } else {
      const pictures = (await ui.findAll({ type: 'Svg' })).map(one => String(one.props.alt))

      expect(pictures, surface).toContain('Whole saved conversation: about 31,000 tokens (an estimate)')
      expect(pictures, surface).toContain('Piece put back, on average: about 700 tokens (an estimate)')

      const bars = (await ui.findAll({ type: 'Svg' })).filter(one => String(one.props.alt).includes('(an estimate)'))

      for (const one of bars) {
        expect(one.props.width, surface).toBe(160)
        expect(String(one.props.source), surface).not.toMatch(/<script|<style|href=|<text/)
      }

      // the short bar is drawn on the same scale as the long one: its piece is 2% of the width, the rest the faint fill
      const short = String(bars[1]?.props.source)

      expect(short, surface).toBe(barSvg(MEMORY.bars[1]!.pieces, shade => (shade === 7 ? BUBBLE : SHADE_HEX[shade]!), 160, 8))
      expect(short, surface).toContain('width="3.2"')
    }

    await ui.press({ key: 'close' })
    await ui.unmount()
  }
})

test('memory: the switch runs `memory off`, toasts the router\'s words and asks again; Back to Live opens the Live drawer', async ($, on) => {
  const { world, calls, toasts, clock } = rowEngine(on, 'three')

  world.tweak = withMemory(MEMORY)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await ui.press({ key: 'live' })
  await ui.press({ key: 'memory' })
  await clock.settle()
  await ui.press({ key: 'memory-switch' })
  await clock.settle()
  expect(calls.filter(c => c[0] === 'memory')).toEqual([['memory', 'off', '--json']])
  expect(toasts.pop()).toBe('Memory is now OFF in this folder, for you alone.')

  world.memoryAnswer = { ok: false, lines: ['It was switched, but another rules file still decides here.'] }
  await ui.press({ key: 'memory-switch' })
  await clock.settle()
  expect(toasts.pop()).toBe('It was switched, but another rules file still decides here.')

  await ui.press({ key: 'memory-back' })
  await clock.settle()
  expect(await ui.find({ type: 'Button', key: 'report' })).toBeDefined()
  expect(await ui.find({ type: 'Button', key: 'memory-switch' })).toBeUndefined()
  await ui.unmount()
})

test('memory: nothing saved yet reads plainly and draws no bar; a switched-off section offers `memory on`', async ($, on) => {
  const { world, clock } = rowEngine(on, 'three')

  world.tweak = withMemory(MEMORY_ZERO)
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await ui.press({ key: 'live' })
  await ui.press({ key: 'memory' })
  await clock.settle()

  const texts = (await walk(ui)).filter(one => one.startsWith('text:')).map(one => one.slice(5))

  expect(texts).toContain('not used yet')
  expect(texts.some(one => one.includes('Not used yet: it only steps in after a compaction, a /clear or a new session.'))).toBe(true)
  expect(texts).toContain('Index file: not built yet.')
  expect((await ui.findAll({ type: 'Svg' })).filter(one => String(one.props.alt).includes('estimate'))).toEqual([])
  await ui.press({ key: 'close' })
  await ui.unmount()

  world.tweak = withMemory({ ...MEMORY_ZERO, state: 'off', status: 'Off', switch: { to: 'on', label: 'Turn on', command: 'memory on' } })

  const off = await $.ui.mount({ ...BAND, surface: 'vscode' })

  await off.press({ key: 'live' })
  await off.press({ key: 'memory' })
  await clock.settle()
  expect((await off.find({ type: 'Button', key: 'memory-switch' }))?.text).toBe('Turn on')
  await off.press({ key: 'memory-switch' })
  await clock.settle()
  await off.unmount()
})

test('memory: a section that is not well formed is left out alone, and the board is drawn as before', async ($, on) => {
  const { world } = rowEngine(on, 'three')

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const bad of [{ ...MEMORY, tiles: 'x' }, { ...MEMORY, switch: null }, { ...MEMORY, bars: [{ label: 'a', text: 'b', pieces: [{ cells: 999, shade: 0 }] }] }, 5]) {
    world.tweak = withMemory(bad)

    const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

    await ui.press({ key: 'live' })
    expect(await ui.find({ type: 'Button', key: 'memory' })).toBeUndefined()
    expect(await ui.find({ type: 'Button', key: 'report' })).toBeDefined()
    await ui.press({ key: 'close' })
    await ui.unmount()
  }
})

// ---- The cold-chat line (0.18.0): the router's `cold` block of `live --json`. The router decides and words it
// ---- (tests/test_cold.py); here: where the row draws it, when it is taken away, and when the row asks again.
const COLD_TEXT =
  'This chat has gone cold: your next message here re-reads up to about 84,000 tokens at full price. For new work, start a new chat.'
const MODEL_TEXT =
  'You changed the model: your next message re-reads up to about 84,000 tokens at full price. Change back to Opus 5.5 to keep the cheap rate.'
const coldBlock = (over: Record<string, unknown> = {}) => ({
  state: 'cold',
  show: true,
  kind: 'cold',
  text: COLD_TEXT,
  tokens: 83908,
  lifetime: 3600,
  idle_s: 324000,
  switched: false,
  check_ms: 60000,
  cold_in_ms: 0,
  ...over,
})
const WARM = coldBlock({ state: 'warm', show: false, kind: '', text: '', idle_s: 60, cold_in_ms: 3_840_000 })
// The askings for the board (with or without the model the chat is set to).
const liveAsks = (calls: string[][]) => calls.filter(c => c[0] === 'live' && c.includes('--json')).length

test('cold line: the last line of the row, in the warning colour, on every surface; a drawer takes its place and closing brings it back', async ($, on) => {
  const { world } = rowEngine(on)

  world.liveExtra = { cold: coldBlock() }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const items = await walk(ui)

    expect(items.indexOf(`text:${COLD_TEXT}`), surface).toBe(items.length - 1)
    expect(items.indexOf('button:close'), surface).toBe(items.length - 2) // right under the top line
    expect((await ui.find({ type: 'Text', text: COLD_TEXT }))?.props.color, surface).toBe('warning')

    for (const key of ['live', 'help']) {
      await ui.press({ key })
      expect(await ui.find({ type: 'Text', text: COLD_TEXT }), `${surface} ${key} open`).toBeUndefined()
      await ui.press({ key })
      expect(await ui.find({ type: 'Text', text: COLD_TEXT }), `${surface} ${key} closed`).toBeDefined()
    }

    await ui.unmount()
  }
})

test('cold line: a folded row keeps it under its one line; the small form and the full row draw it too', async ($, on) => {
  const { world, clock } = rowEngine(on)

  world.liveExtra = { cold: coldBlock() }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'close' }) // nothing open: the row folds
    await clock.settle()
    expect(await ui.find({ type: 'Button', key: 'show' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: COLD_TEXT }), surface).toBeDefined()
    await ui.press({ key: 'show' })
    await clock.settle()
    await ui.unmount()
  }

  for (const band of ['compact', 'always']) {
    world.band = band
    await $.turn.complete(TURN_END)
    await clock.settle()

    for (const surface of SURFACES) {
      const ui = await $.ui.mount({ ...BAND, surface })

      expect(await ui.find({ type: 'Text', text: COLD_TEXT }), `${band} ${surface}`).toBeDefined()
      expect((await ui.find({ type: 'Text', text: COLD_TEXT }))?.props.color, `${band} ${surface}`).toBe('warning')
      await ui.unmount()
    }
  }

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  await ui.press({ key: 'live' }) // the full row: the board takes its place
  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeUndefined()
  await ui.unmount()
})

test('cold line: nothing where the router says not to show, sends no words, sends a malformed block, or the board is old', async ($, on) => {
  const { world, clock } = rowEngine(on)

  world.liveExtra = { cold: coldBlock({ show: false }) }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeUndefined()

  for (const cold of [coldBlock({ text: '' }), coldBlock({ check_ms: '60000' }), coldBlock({ show: 'yes' }), 'cold', null]) {
    world.liveExtra = { cold }
    await $.turn.complete(TURN_END)
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: /gone cold/ }), JSON.stringify(cold)).toBeUndefined()
    expect(await ui.find({ type: 'Button', key: 'live' }), JSON.stringify(cold)).toBeDefined() // the row stays whole
  }

  world.liveExtra = { cold: coldBlock() }
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeDefined()

  world.liveError = 'The board could not be read (ValueError: x).' // the next call fails: the board is old
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeUndefined()
  await ui.unmount()
})

test('cold line: the next reply takes it away, and the changed-model line is drawn the same way', async ($, on) => {
  const { world, clock } = rowEngine(on)

  world.liveExtra = { cold: coldBlock() }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeDefined()
  world.liveExtra = { cold: WARM } // the person sent a message and Claude answered: the chat is warm again
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeUndefined()

  world.liveExtra = { cold: coldBlock({ state: 'warm', kind: 'model', text: MODEL_TEXT, switched: true, cold_in_ms: 3_000_000 }) }
  await $.turn.complete(TURN_END)
  await clock.settle()
  expect((await ui.find({ type: 'Text', text: MODEL_TEXT }))?.props.color).toBe('warning')
  await ui.unmount()
})

test('cold check: one look a minute runs nothing until the time the router named; then one asking, and none after', async ($, on) => {
  const { world, calls, clock } = rowEngine(on)

  world.liveExtra = { cold: { ...WARM, cold_in_ms: 150_000 } }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  const before = liveAsks(calls)
  const runs = calls.length

  await clock.advance(60_000)
  await clock.advance(60_000) // two looks, before the chat would be cold: no program is run
  expect([liveAsks(calls), calls.length]).toEqual([before, runs])
  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeUndefined()

  world.liveExtra = { cold: coldBlock() }
  await clock.advance(60_000) // the look after the router's time: one asking, and the line is there
  await clock.settle()
  expect(liveAsks(calls)).toBe(before + 1)
  expect(await ui.find({ type: 'Text', text: COLD_TEXT })).toBeDefined()

  await clock.advance(600_000) // cold already: the looks ask nothing more
  expect(liveAsks(calls)).toBe(before + 1)
  await ui.unmount()
})

test('cold check: a model changed in the picker is seen at the next look and sent with the asking; the same model asks nothing', async ($, on) => {
  const { world, calls, clock } = rowEngine(on)

  world.chatModel = 'claude-opus-5-5'
  world.liveExtra = { cold: WARM }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  const lastAsk = () => calls.filter(c => c[0] === 'live' && c.includes('--json')).at(-1)?.join(' ')

  expect(lastAsk()).toBe('live --json --session S1 --transcript /chats/S1.jsonl --chat-model claude-opus-5-5')

  const before = liveAsks(calls)

  await clock.advance(60_000)
  expect(liveAsks(calls)).toBe(before)

  world.chatModel = 'claude-sonnet-5-5'
  world.liveExtra = { cold: coldBlock({ state: 'warm', kind: 'model', text: MODEL_TEXT, switched: true, cold_in_ms: 3_000_000 }) }
  await clock.advance(60_000)
  await clock.settle()
  expect(liveAsks(calls)).toBe(before + 1)
  expect(lastAsk()).toBe('live --json --session S1 --transcript /chats/S1.jsonl --chat-model claude-sonnet-5-5')
  expect(await ui.find({ type: 'Text', text: MODEL_TEXT })).toBeDefined()

  await clock.advance(60_000)
  expect(liveAsks(calls)).toBe(before + 1)
  await ui.unmount()
})

test('cold check: without a cold block (switched off, or an older router) there is no look and nothing is asked on a timer', async ($, on) => {
  const { world, calls, clock } = rowEngine(on)

  world.chatModel = 'claude-opus-5-5'
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  const runs = calls.length

  world.chatModel = 'claude-sonnet-5-5'
  await clock.advance(600_000)
  expect(calls.length).toBe(runs)
  expect(await ui.find({ type: 'Text', text: /gone cold|changed the model/ })).toBeUndefined()
  await ui.unmount()
})
