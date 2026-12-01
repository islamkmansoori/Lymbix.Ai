// Tests for the row above the prompt box: hooks/band.tsx and the files it imports. Run: claude plugin test .
// Nothing sits beneath the plugin here: each hook below stands for the engine, and the `process.run` one stands
// for `scripts/router.py`, answering `routing` and `live` with the fields that script sends (its own behaviour
// is checked by tests/test_router.py). The live board has its own file, tests/board.test.tsx.
import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const
const HOME = 'https://github.com/islamkmansoori/Lymbix.Ai'
const CHOICES = [
  { value: 'on', label: 'On (agents only)' },
  { value: 'off', label: 'Off' },
]
const EXPLAIN_ON = [
  'Lymbix picks the model for agents only: the side tasks Claude starts (subagents).',
  'Your main chat is not changed. Its model is the one you pick (model picker or /model).',
  'Savings shown are estimates at API list prices. They are not your bill.',
]
const EXPLAIN_OFF = [
  "Lymbix is off in this folder: agents run on your main chat's model.",
  'Your main chat is not changed. Its model is the one you pick (model picker or /model).',
  'Pick "On (agents only)" to let it choose a model for each agent.',
]
const SAID_ON = 'Lymbix is on in this folder: it picks a model for each agent. Your main chat keeps your model.'
const SAID_OFF = "Lymbix is off in this folder: agents run on your main chat's model."
const USAGE = 'Use /routing, /routing on, /routing off, /routing help or /routing live.'
const NOT_WRITTEN = 'Could not write .claude/model-router.local.json (read-only). Nothing was switched.'
const BROKEN_RULES =
  '.claude/model-router.json is not valid JSON (line 3). Subagents are not routed until it is fixed; ' +
  'delete the file to go back to the built-in rules.'
// The one sentence the module words itself.
const NO_PYTHON =
  'Lymbix is not working: its router did not answer (it needs Python 3.9 or later), so agents (subagents) may not be routed.'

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

// The figure the router puts in the row, or none.
type Figure = { text: string; tone: string; arrow: string; arrow_tone: string; estimate?: boolean } | null

// Whether anything of the row is in a drawing: its buttons, its picker, its link or its words.
const hasRow = async (ui: { find: (query: { type: string; text?: RegExp }) => Promise<unknown> }) => {
  const found = await Promise.all([
    ui.find({ type: 'Button' }),
    ui.find({ type: 'Select' }),
    ui.find({ type: 'Link' }),
    ui.find({ type: 'Text', text: /Lymbix/ }),
  ])

  return found.some(one => one !== undefined)
}

const ran = (exitCode: number, stdout: string) => ({
  exitCode,
  stdout,
  stderr: '',
  isStdoutTruncated: false,
  isStderrTruncated: false,
})

// Stands for the engine and for the router: answers every call the module makes, and remembers them.
// `first` lays fields over the router's answer to `routing`, for the states that differ from the usual one.
const engine = (on: On, first: Record<string, unknown> = {}) => {
  const calls: string[][] = []
  const toasts: string[] = []
  // What the status line reads after each change; `undefined` stands for no line.
  const lines: (string | undefined)[] = []
  const helperCalls: unknown[] = []
  const world = {
    isOn: first.on !== false,
    hasPython: true,
    isBroken: false, // the rules file cannot be read
    hasLabel: true, // the router sends its label with that reason
    isReadOnly: false, // the switch cannot be written
    said: '',
    problem: '',
    figure: null as Figure,
    chips: null as unknown, // the small row's buttons and marks, as the board sends them (none: left out)
  }
  const clock = mock.clock(on) // moves only when a test moves it, so no timer of the module runs unasked

  // What `routing --json` prints, field for field.
  const routing = () => ({
    on: world.isOn,
    where: world.isOn ? 'default' : 'switch',
    by: 'plugin',
    by_version: '0.12.0',
    can_switch: true,
    why: '',
    band: 'always',
    name: 'Lymbix',
    last: { chosen: 'sonnet/medium', time: '2026-11-30T10:00:30' },
    count: 3,
    version: '0.12.0',
    home: HOME,
    value: world.isOn ? 'on' : 'off',
    choices: CHOICES,
    flip: world.isOn ? { value: 'off', label: 'Turn off' } : { value: 'on', label: 'Turn on' },
    words: {
      help: 'What is this?',
      help_open: 'Hide',
      live: 'Live',
      live_open: 'Hide live',
      link: 'GitHub',
      on: 'On',
      off: 'Off',
      close: 'Close',
      broken: 'Lymbix is not working.',
      stale: 'The board could not be updated. /routing says why.',
      usage: USAGE,
    },
    explain: world.isOn ? EXPLAIN_ON : EXPLAIN_OFF,
    line: world.isOn ? '● Auto model: On · agents only · /routing' : '○ Auto model: Off · /routing',
    said: world.said,
    timing: { after_start_ms: 1500 },
    ...first,
    ok: world.problem === '',
    problem: world.problem,
  })
  // What `live --json` prints before any helper has started, with the figure a test wants in the row.
  const live = () => ({
    live: 1,
    version: '0.12.0',
    session: 'S1',
    found: true,
    complete: true,
    routing: routing(),
    ticker: world.figure,
    ...(world.chips === null ? {} : { chips: world.chips }),
    // the router's own one-line form of the row, with the figure when there is one
    line: world.isOn
      ? `● Auto model: On · ${world.figure ? `${world.figure.text}${world.figure.arrow ? ` ${world.figure.arrow}` : ''}` : 'agents only'} · /routing`
      : '○ Auto model: Off · /routing',
    board: {
      head: 'Live · this chat · main chat on Opus 5.5 (your pick)',
      spark: '',
      columns: [
        { key: 'title', width: 28 },
        { key: 'model', width: 20, min_columns: 67 },
        { key: 'tokens', width: 10, align: 'end', min_columns: 79 },
        { key: 'saved', width: 13, align: 'end' },
      ],
      rows: [],
      more: '',
      // before any helper the router sends a total of empty strings, never null
      total: { mark: '', title: '', model: '', tokens: '', saved: '', tone: 'plain', arrow: '', arrow_tone: 'plain' },
      note: '',
      empty: 'No agents yet in this chat. When Claude starts one, it shows here with its model.',
    },
    numbers: { main: { model: 'claude-opus-5-5', effort: 'high' }, tasks: [], total: { tasks: 0 }, series: [] },
    refresh_ms: 0,
    took_ms: 1.6,
  })

  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'S1' }))
  on('session.info', () => ({ value: { transcriptPath: '/chats/S1.jsonl' } }))
  on('command.register', () => ({ value: { command: 'routing' } }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('tool.call', (_, e) => {
    helperCalls.push(e)

    return { result: { status: 'completed' } }
  })
  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('ui.status', (_, e) => {
    lines.push(e.text)

    return { value: undefined }
  })
  on('process.run', (_, e) => {
    const args = e.argv.slice(e.argv.findIndex(word => word.endsWith('scripts/router.py')) + 1)
    const isJson = args.includes('--json')

    calls.push([...args])

    if (!world.hasPython) {
      return { value: ran(127, '') }
    }

    if (world.isBroken) {
      const label = world.hasLabel ? { words: { broken: 'Lymbix is not working.' } } : {}

      return { value: ran(2, isJson ? JSON.stringify({ error: BROKEN_RULES, ...label }) : BROKEN_RULES) }
    }

    world.said = ''
    world.problem = ''

    if (args[0] === 'routing' && (args[1] === 'on' || args[1] === 'off')) {
      if (world.isReadOnly) {
        world.problem = NOT_WRITTEN
      } else {
        world.isOn = args[1] === 'on'
        world.said = world.isOn ? SAID_ON : SAID_OFF
      }
    }

    if (isJson) {
      return { value: ran(world.problem === '' ? 0 : 1, JSON.stringify(args[0] === 'live' ? live() : routing())) }
    }

    if (args[0] === 'live') {
      return { value: ran(0, live().board.empty) }
    }

    if (args.includes('--explain')) {
      return { value: ran(0, (world.isOn ? EXPLAIN_ON : EXPLAIN_OFF).join('\n')) }
    }

    // The router names its own command line here, as it does.
    const [now, other] = world.isOn ? ['ON', 'off'] : ['OFF', 'on']

    return { value: ran(0, `Automatic routing: ${now} in this folder. Switch: \`routing ${other}\`.`) }
  })

  // A turn ends, and what the module started for it has run.
  const endTurn = async ($: { turn: { complete: (e: typeof TURN_END) => Promise<unknown> } }) => {
    await $.turn.complete(TURN_END)
    await clock.settle()
  }

  return { calls, toasts, lines, helperCalls, world, clock, endTurn }
}

test('on, with no helper yet: a picker, two buttons and a link; a phone gets words and a button', async ($, on) => {
  const { calls } = engine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  // One call at the start, for the board and the row together, with this chat's id and its transcript file.
  expect(calls).toEqual([['live', '--json', '--session', 'S1', '--transcript', '/chats/S1.jsonl']])

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const picker = await ui.find({ type: 'Select' })
    const help = await ui.find({ type: 'Button', key: 'help' })
    const live = await ui.find({ type: 'Button', key: 'live' })

    expect([help?.text, help?.props.plain, help?.props.dimColor], surface).toEqual(['What is this?', true, true])
    expect([live?.text, live?.props.plain, live?.props.dimColor], surface).toEqual(['Live', true, true])
    expect((await ui.find({ type: 'Link' }))?.props, surface).toEqual({ href: HOME, label: 'GitHub' })
    expect(await ui.find({ type: 'Text', text: /est\.|models picked for|last:/ }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Text', text: EXPLAIN_ON[0] }), surface).toBeUndefined()

    if (surface === 'mobile') {
      // A phone may draw nothing for a picker, so it gets the same words as text, and one button.
      expect(picker, surface).toBeUndefined()
      expect((await ui.find({ type: 'Text', text: /^Lymbix:/ }))?.text).toBe('Lymbix: On (agents only)')
      expect((await ui.find({ type: 'Button', key: 'flip' }))?.text).toBe('Turn off')
    } else {
      expect(picker?.props.label, surface).toBe('Lymbix:')
      expect(picker?.props.value, surface).toBe('on')
      expect(picker?.props.options, surface).toEqual(CHOICES)
      expect(await ui.find({ type: 'Button', key: 'flip' }), surface).toBeUndefined()
    }

    await ui.unmount()
  }

  expect(calls.length).toBe(1) // drawing never runs the router
})

test('a pick runs `routing <value> --json`, the row follows, and the toast is what the router said', async ($, on) => {
  const { calls, toasts } = engine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    if (surface === 'mobile') {
      await ui.press({ key: 'flip' })
      expect((await ui.find({ type: 'Text', text: /^Lymbix:/ }))?.text).toBe('Lymbix: Off')
      expect((await ui.find({ type: 'Button', key: 'flip' }))?.text).toBe('Turn on')
      await ui.press({ key: 'flip' })
      expect((await ui.find({ type: 'Text', text: /^Lymbix:/ }))?.text).toBe('Lymbix: On (agents only)')
    } else {
      await ui.select({ key: 'routing', value: 'on' }) // the choice it already shows: nothing is asked
      await ui.select({ key: 'routing', value: 'off' })
      expect((await ui.find({ type: 'Select' }))?.props.value, surface).toBe('off') // drawn again, with no remount
      await ui.select({ key: 'routing', value: 'on' })
      expect((await ui.find({ type: 'Select' }))?.props.value, surface).toBe('on')
    }

    await ui.unmount()
  }

  const picks = calls.filter(c => c[0] === 'routing')

  expect(picks.filter(c => c.join(' ') === 'routing off --json --session S1').length).toBe(SURFACES.length)
  expect(picks.filter(c => c.join(' ') === 'routing on --json --session S1').length).toBe(SURFACES.length)
  expect(picks.length).toBe(SURFACES.length * 2)
  expect(toasts).toEqual(SURFACES.flatMap(() => [SAID_OFF, SAID_ON]))
})

test('a pick that could not be written, or that no Python answered: the toast says why', async ($, on) => {
  const { toasts, world } = engine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const turnOff = () =>
      surface === 'mobile' ? ui.press({ key: 'flip' }) : ui.select({ key: 'routing', value: 'off' })

    world.isReadOnly = true
    await turnOff()
    expect(toasts.pop(), surface).toBe(NOT_WRITTEN) // the router's reason
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?') // the row stays

    world.isReadOnly = false
    world.hasPython = false
    await turnOff()
    expect(toasts.pop(), surface).toBe(NO_PYTHON)
    expect((await ui.find({ type: 'Text' }))?.text, surface).toBe(NO_PYTHON) // and the row says the same
    world.hasPython = true
    await $.command.run({ command: 'routing', args: '', ...TYPED })
    await ui.unmount()
  }

  expect(toasts).toEqual([])
})

test('off: the picker reads Off and the explainer says how to turn it on', async ($, on) => {
  engine(on, { on: false })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    if (surface === 'mobile') {
      expect((await ui.find({ type: 'Text', text: /^Lymbix:/ }))?.text).toBe('Lymbix: Off')
      expect((await ui.find({ type: 'Button', key: 'flip' }))?.text).toBe('Turn on')
    } else {
      expect((await ui.find({ type: 'Select' }))?.props.value, surface).toBe('off')
    }

    await ui.press({ key: 'help' })

    for (const line of EXPLAIN_OFF) {
      expect((await ui.find({ type: 'Text', text: line }))?.props.dimColor, `${surface}: ${line}`).toBe(true)
    }

    await ui.press({ key: 'help' })
    await ui.unmount()
  }
})

test('What is this? opens the three lines and reads Hide; pressing again closes them', async ($, on) => {
  const { calls } = engine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    await ui.press({ key: 'help' }) // no remount: the write to `$.state` draws the row again
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('Hide')
    expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Live')

    for (const line of EXPLAIN_ON) {
      expect((await ui.find({ type: 'Text', text: line }))?.props.dimColor, `${surface}: ${line}`).toBe(true)
    }

    await ui.press({ key: 'help' })
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?')
    expect(await ui.find({ type: 'Text', text: EXPLAIN_ON[0] }), surface).toBeUndefined()
    await ui.unmount()
  }

  expect(calls.length).toBe(1) // the lines came with the first answer: opening them asks nothing
})

test('the figure is in the row only when the router sends one, in the color of its tone', async ($, on) => {
  const { world, endTurn } = engine(on)
  const figures = [
    { figure: { text: 'est. +$0.31', tone: 'good', arrow: '▲', arrow_tone: 'good' }, color: 'success' },
    { figure: { text: 'est. -$0.04', tone: 'bad', arrow: '▼', arrow_tone: 'bad' }, color: 'error' },
    { figure: { text: 'models picked for 3 agents', tone: 'plain', arrow: '', arrow_tone: 'plain' }, color: 'inactive' },
  ]

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    for (const { figure, color } of figures) {
      world.figure = figure
      await endTurn($)

      const shown = await ui.find({ type: 'Text', text: figure.text })
      const arrow = await ui.find({ type: 'Text', text: /^[▲▼]$/ })

      expect(shown?.props.color, `${surface}: ${figure.text}`).toBe(color)
      expect(arrow?.text, `${surface}: ${figure.text}`).toBe(figure.arrow === '' ? undefined : figure.arrow)
      expect(arrow?.props.color, `${surface}: ${figure.text}`).toBe(figure.arrow === '' ? undefined : color)
    }

    world.figure = null
    await endTurn($)
    expect(await ui.find({ type: 'Text', text: /est\.|models picked for|[▲▼]/ }), surface).toBeUndefined()
    await ui.unmount()
  }
})

test('with no Python the row says so in one sentence, and has no picker and no buttons', async ($, on) => {
  const { world, calls, endTurn } = engine(on)

  world.hasPython = false
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Text', text: /Lymbix/ }))?.text, surface).toBe(NO_PYTHON)
    expect(await ui.find({ type: 'Select' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Button' }), surface).toBeUndefined()
    await ui.unmount()
  }

  // Each of the three ways to start Python was tried for the board, then for the plain question.
  expect(calls.map(c => c[0])).toEqual(['live', 'live', 'live', 'routing', 'routing', 'routing'])

  // Python is there again: the next thing that happens brings the row back.
  world.hasPython = true
  await endTurn($)

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect((await ui.find({ type: 'Select' }))?.props.value).toBe('on')
  await ui.unmount()
})

test("a rules file that cannot be read: the row gives the router's label and reason, and no control", async ($, on) => {
  const { world, endTurn } = engine(on)

  world.isBroken = true
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Text' }))?.text, surface).toBe(`Lymbix is not working. ${BROKEN_RULES}`)
    expect(await ui.find({ type: 'Select' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Button' }), surface).toBeUndefined()
    await ui.unmount()
  }

  // The file is mended: the next thing that happens brings the row back.
  world.isBroken = false
  await endTurn($)

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect((await ui.find({ type: 'Select' }))?.props.value).toBe('on')
  await ui.unmount()
})

test('a reason that comes with no label is drawn alone, or under the last label the router sent', async ($, on) => {
  const { world, endTurn } = engine(on)

  world.isBroken = true
  world.hasLabel = false
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Text' }))?.text, surface).toBe(BROKEN_RULES)
    expect(await ui.find({ type: 'Button' }), surface).toBeUndefined()
    await ui.unmount()
  }

  // The file is mended, the router answers, and then the file breaks again: its label is known by now.
  world.isBroken = false
  await $.command.run({ command: 'routing', args: '', ...TYPED })
  world.isBroken = true
  await endTurn($)

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Text' }))?.text, surface).toBe(`Lymbix is not working. ${BROKEN_RULES}`)
    expect(await ui.find({ type: 'Button' }), surface).toBeUndefined()
    await ui.unmount()
  }
})

test('where an older copy routes, the row gives the reason and no picker, and still explains itself', async ($, on) => {
  const older = { by: 'project', by_version: '0.10.0', can_switch: false, why: 'Run `share` to update it.' }
  const { world } = engine(on, older)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const [isOn, words] of [
    [true, 'Lymbix: On. Run `share` to update it.'],
    [false, 'Lymbix: Off. Run `share` to update it.'],
  ] as const) {
    world.isOn = isOn
    await $.command.run({ command: 'routing', args: '', ...TYPED })

    for (const surface of SURFACES) {
      const ui = await $.ui.mount({ ...BAND, surface })

      expect((await ui.find({ type: 'Text', text: /^Lymbix:/ }))?.text, surface).toBe(words)
      expect(await ui.find({ type: 'Select' }), surface).toBeUndefined()
      expect(await ui.find({ type: 'Button', key: 'flip' }), surface).toBeUndefined()
      expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?')
      expect((await ui.find({ type: 'Button', key: 'live' }))?.text, surface).toBe('Live')
      expect((await ui.find({ type: 'Link' }))?.props.href, surface).toBe(HOME)
      await ui.unmount()
    }
  }
})

test('an answer without the three newer words is drawn all the same, from the words it has', async ($, on) => {
  const words = {
    help: 'What is this?',
    help_open: 'Hide',
    live: 'Live',
    live_open: 'Hide live',
    link: 'GitHub',
    broken: 'Lymbix is not working.',
    stale: 'The board could not be updated. /routing says why.',
  }
  const { calls } = engine(on, { can_switch: false, why: 'Run `share` to update it.', words })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    // No one word for the state: the label of the choice in force stands in.
    expect((await ui.find({ type: 'Text', text: /^Lymbix:/ }))?.text, surface).toBe(
      'Lymbix: On (agents only). Run `share` to update it.',
    )
    await ui.unmount()
  }

  // No line of the words a command takes: a word it does not know gets how routing stands, and switches nothing.
  expect(await $.command.run({ command: 'routing', args: 'maybe', ...TYPED })).toEqual({
    text: 'Automatic routing: ON in this folder. Switch: `/routing off`.',
  })
  expect(calls.some(c => c.includes('maybe') || c.includes('on') || c.includes('off'))).toBe(false)
})

test('a rules file can hide the row while routing is on, and a survey always has the band to itself', async ($, on) => {
  engine(on, { band: 'when_off' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    await $.command.run({ command: 'routing', args: 'on', ...TYPED })

    const hidden = await $.ui.mount({ ...BAND, surface })

    expect(await hasRow(hidden), surface).toBe(false)
    await hidden.unmount()

    await $.command.run({ command: 'routing', args: 'off', ...TYPED })

    const shown = await $.ui.mount({ ...BAND, surface })

    expect((await shown.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('What is this?')
    await shown.unmount()

    const survey = await $.ui.mount({ ...BAND, surface, props: { ...BAND.props, hasSurvey: true } })

    expect(await hasRow(survey), surface).toBe(false)
    await survey.unmount()
  }
})

test('a rules file can hide the row for good: nothing is drawn, on or off', async ($, on) => {
  engine(on, { band: 'never' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    for (const args of ['off', 'on']) {
      await $.command.run({ command: 'routing', args, ...TYPED })

      const ui = await $.ui.mount({ ...BAND, surface })

      expect(await hasRow(ui), `${surface}: ${args}`).toBe(false)
      await ui.unmount()
    }
  }
})

test('by the default rule the row is one status line: no box until /routing opens it, and Close shuts it', async ($, on) => {
  const { lines, world, clock } = engine(on, { band: 'line' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  for (const surface of SURFACES) {
    let ui = await $.ui.mount({ ...BAND, surface })

    expect(await hasRow(ui), surface).toBe(false) // closed: nothing of the row is drawn
    expect(lines.at(-1), surface).toBe('● Auto model: On · agents only · /routing') // the router's own line stands in for it

    await $.command.run({ command: 'routing', args: '', ...TYPED })
    await clock.settle()
    await ui.unmount()
    ui = await $.ui.mount({ ...BAND, surface })
    expect(await hasRow(ui), surface).toBe(true) // open: the row with its switch
    expect((await ui.find({ type: 'Button', key: 'close' }))?.text, surface).toBe('Close')
    expect(lines.at(-1), surface).toBeUndefined() // and the line is taken away

    await ui.press({ key: 'help' }) // the explainer opens and closes under the open row
    expect(await ui.find({ type: 'Text', text: EXPLAIN_ON[0] }), surface).toBeDefined()
    await ui.press({ key: 'help' })
    expect(await ui.find({ type: 'Text', text: EXPLAIN_ON[0] }), surface).toBeUndefined()
    expect(await hasRow(ui), surface).toBe(true) // the row itself stays until it is closed

    await ui.press({ key: 'close' })
    await clock.settle()
    await ui.unmount()
    ui = await $.ui.mount({ ...BAND, surface })
    expect(await hasRow(ui), surface).toBe(false)
    expect(lines.at(-1), surface).toBe('● Auto model: On · agents only · /routing')
    await ui.unmount()
  }

  // switched off from the keyboard: the line follows, and `/routing close` shuts an open row
  world.isOn = true
  await $.command.run({ command: 'routing', args: 'off', ...TYPED })
  await clock.settle()
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(lines.at(-1)).toBe('○ Auto model: Off · /routing')
  await $.command.run({ command: 'routing', args: 'on', ...TYPED })
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
})

test('the status line carries the figure the router sent with the board', async ($, on) => {
  const { lines, world, clock, endTurn } = engine(on, { band: 'line' })

  world.figure = { text: 'est. +$0.31', tone: 'good', arrow: '▲', arrow_tone: 'good' }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()
  await endTurn($)
  expect(lines.at(-1)).toBe('● Auto model: On · est. +$0.31 ▲ · /routing')
})

test('/routing, /routing off and /routing on run the router and answer in its words', async ($, on) => {
  const { calls } = engine(on)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const off = await $.command.run({ command: 'routing', args: ' off ', ...TYPED })
  const state = await $.command.run({ command: 'routing', args: '', ...TYPED })
  const wrong = await $.command.run({ command: 'routing', args: 'maybe', ...TYPED })
  const back = await $.command.run({ command: 'routing', args: 'ON', ...TYPED })

  // The router names its command line (`routing on`); the answer names the slash command.
  expect(off).toEqual({ text: 'Automatic routing: OFF in this folder. Switch: `/routing on`.' })
  expect(state).toEqual({ text: 'Automatic routing: OFF in this folder. Switch: `/routing on`.' })
  // A word the module does not know switches nothing: the router's line of the words it takes is the answer.
  expect(wrong).toEqual({ text: USAGE })
  expect(back).toEqual({ text: 'Automatic routing: ON in this folder. Switch: `/routing off`.' })
  expect(calls.filter(c => c.join(' ') === 'routing off').length).toBe(1)
  expect(calls.filter(c => c.join(' ') === 'routing on').length).toBe(1)
  expect(calls.some(c => c.includes('maybe'))).toBe(false)

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  expect((await ui.find({ type: 'Select' }))?.props.value).toBe('on') // the row followed the command
  await ui.unmount()
})

test('/routing help prints the explainer and opens it under the row', async ($, on) => {
  const { calls } = engine(on)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect(await ui.find({ type: 'Text', text: EXPLAIN_ON[0] }), surface).toBeUndefined()
    expect(await $.command.run({ command: 'routing', args: 'help', ...TYPED }), surface).toEqual({
      text: EXPLAIN_ON.join('\n'),
    })
    expect((await ui.find({ type: 'Button', key: 'help' }))?.text, surface).toBe('Hide')

    for (const line of EXPLAIN_ON) {
      expect(await ui.find({ type: 'Text', text: line }), `${surface}: ${line}`).toBeDefined()
    }

    await ui.press({ key: 'help' })
    await ui.unmount()
  }

  expect(calls.filter(c => c.join(' ') === 'routing --explain').length).toBe(SURFACES.length)
})

test('with no Python a slash command says so too', async ($, on) => {
  const { world } = engine(on)

  world.hasPython = false
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  for (const args of ['', 'off', 'help', 'live']) {
    expect(await $.command.run({ command: 'routing', args, ...TYPED }), args).toEqual({ text: NO_PYTHON })
  }
})

test('a helper call is passed on as it came, and its answer comes back as it was', async ($, on) => {
  const { world, helperCalls, clock, calls } = engine(on)
  const call = { tool: 'Agent', description: 'Find the login code', prompt: 'Where is the login code?' } as const

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const fine = await $.tool.call(call)

  await clock.advance(60000)
  world.hasPython = false

  const broken = await $.tool.call(call)

  await clock.advance(60000)
  expect(calls.filter(c => c[0] === 'live').length).toBeGreaterThan(2) // the module did look at each call
  expect(helperCalls.length).toBe(2)

  for (const seen of helperCalls) {
    // What the tool was called with, and the id the engine gave the call: no model, no effort, nothing added.
    expect(Object.keys(seen as object).sort()).toEqual(['description', 'prompt', 'tool', 'tool_use_id'])
    expect(seen).toMatchObject(call)
  }

  expect(fine).toEqual({ result: { status: 'completed' } })
  expect(broken).toEqual({ result: { status: 'completed' } })
})

// The small row (`band` is `compact`): two buttons and the figure, in the router's words and marks.
const CHIPS_IDLE = {
  main: { text: 'Auto model: On', tone: 'good' },
  agents: { text: '17 agents', tone: 'plain' },
  frames: [
    ['●', '○'],
    ['◉', '○'],
    ['○', '○'],
    ['◉', '○'],
  ],
  steady: ['●', '○'],
  ms: 700,
  for_ms: 0,
}
const CHIPS_WORK = {
  ...CHIPS_IDLE,
  agents: { text: '2 agents working', tone: 'good' },
  frames: [
    ['●', '◐'],
    ['◉', '◓'],
    ['○', '◑'],
    ['◉', '◒'],
  ],
  ms: 300,
  for_ms: 9000,
}
const ESTIMATE = { text: 'est. +$0.42', tone: 'good', arrow: '▲', arrow_tone: 'good', estimate: true }

// The small row's two parts are Buttons on every surface but VS Code, where they are filled bubbles with a link.
const HREFS = { open: 'http://lymbix/row', agents: 'http://lymbix/live-board' }
type Finder = {
  find: (q: { type: string; key?: string; text?: string | RegExp }) => Promise<{ text?: string; props: Record<string, any> } | undefined>
  findAll: (q: { type: string }) => Promise<{ text?: string; props: Record<string, any> }[]>
  press: (t: { key: string; link?: { href: string } }) => Promise<unknown>
}
// Whether the part is drawn, whichever way the surface draws it.
const hasPart = async (ui: Finder, surface: string, key: 'open' | 'agents') =>
  (await ui.find({ type: surface === 'vscode' ? 'Markdown' : 'Button', key })) !== undefined
// The part's words (with its mark in front on a Button, whose label carries both).
const partText = async (ui: Finder, surface: string, key: 'open' | 'agents') =>
  surface === 'vscode'
    ? (await ui.find({ type: 'Markdown', key }))?.props.text
    : (await ui.find({ type: 'Button', key }))?.props.label
const pressPart = (ui: Finder, surface: string, key: 'open' | 'agents') =>
  surface === 'vscode' ? ui.press({ key, link: { href: HREFS[key] } }) : ui.press({ key })

test('compact: two buttons and the figure in the router\'s words on every surface; no status text', async ($, on) => {
  const { calls, lines, world, clock } = engine(on, { band: 'compact', chips: CHIPS_IDLE })

  world.chips = CHIPS_IDLE
  world.figure = ESTIMATE
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    if (surface === 'vscode') {
      // two filled bubbles, each a mark and a text link; no Button
      expect(await ui.find({ type: 'Button' }), surface).toBeUndefined()
      expect(await partText(ui, surface, 'open'), surface).toBe(`[Auto model: On](${HREFS.open})`)
      expect(await partText(ui, surface, 'agents'), surface).toBe(`[17 agents](${HREFS.agents})`)

      const boxes = (await ui.findAll({ type: 'Box' })).filter(one => one.props.backgroundColor === '#8080802e')

      expect(boxes.length, surface).toBe(2)
      expect(boxes.every(one => one.props.borderStyle === 'round' && one.props.borderColor === '#00000000'), surface).toBe(true)

      const good = await ui.find({ type: 'Text', text: '●' })
      const plain = await ui.find({ type: 'Text', text: '○' })

      expect([good?.props.color, good?.props.dimColor], surface).toEqual(['#89d185', undefined]) // tone good
      expect([plain?.props.color, plain?.props.dimColor], surface).toEqual(['inactive', true]) // tone plain
    } else {
      const open = await ui.find({ type: 'Button', key: 'open' })
      const agents = await ui.find({ type: 'Button', key: 'agents' })

      expect([open?.props.label, open?.props.dimColor], surface).toEqual(['● Auto model: On', true])
      expect([agents?.props.label, agents?.props.dimColor], surface).toEqual(['○ 17 agents', true])
      expect(await ui.find({ type: 'Text', text: '●' }), surface).toBeDefined() // the mark in the tone's color
    }

    expect(await ui.find({ type: 'Text', text: 'est. +$0.42' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Text', text: '▲' }), surface).toBeDefined()
    expect(await ui.find({ type: 'Select' }), surface).toBeUndefined()
    expect(await ui.find({ type: 'Link' }), surface).toBeUndefined()
    await ui.unmount()
  }

  expect(calls.length).toBe(1) // drawing asks nothing
  expect(lines.filter(one => one !== undefined)).toEqual([]) // no status text, ever
})

test('compact: no agents button where the router sends none; no figure unless it is an estimate', async ($, on) => {
  const { world, clock } = engine(on, { band: 'compact' })

  world.chips = { ...CHIPS_IDLE, agents: null, frames: [], steady: ['○', ''], main: { text: 'Auto model: Off', tone: 'plain' } }
  world.figure = { ...ESTIMATE, estimate: false }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })

  expect((await ui.find({ type: 'Button', key: 'open' }))?.props.label).toBe('○ Auto model: Off')
  expect(await ui.find({ type: 'Button', key: 'agents' })).toBeUndefined()

  const vs = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await hasPart(vs, 'vscode', 'agents')).toBe(false)
  await vs.unmount()
  expect(await ui.find({ type: 'Text', text: 'est. +$0.42' })).toBeUndefined()
  await ui.unmount()
})

test('compact: with no chips at all one button carries the router\'s name', async ($, on) => {
  const { clock } = engine(on, { band: 'compact' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  for (const surface of ['terminal', 'vscode'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect(await partText(ui, surface, 'open'), surface).toBe(surface === 'vscode' ? `[Lymbix](${HREFS.open})` : 'Lymbix')
    expect(await hasPart(ui, surface, 'agents'), surface).toBe(false)
    await ui.unmount()
  }
})

test('compact: a press on the first button opens the row and asks again, on the second opens the board, and Close brings the small row back', async ($, on) => {
  const { calls, world, clock } = engine(on, { band: 'compact' })

  world.chips = CHIPS_IDLE
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })
    const before = calls.length

    await pressPart(ui, surface, 'open')
    await clock.settle()
    expect(calls.length, surface).toBe(before + 1) // the router is asked again
    expect(await hasPart(ui, surface, 'agents'), surface).toBe(false) // the whole row is drawn
    expect((await ui.find({ type: 'Button', key: 'close' }))?.text, surface).toBe('Close')
    expect(await hasRow(ui), surface).toBe(true)

    await ui.press({ key: 'close' })
    await clock.settle()
    expect(await hasPart(ui, surface, 'open'), surface).toBe(true)
    expect(await ui.find({ type: 'Button', key: 'help' }), surface).toBeUndefined()

    await pressPart(ui, surface, 'agents')
    await clock.settle()
    expect(await ui.find({ type: 'Text', text: /^Live/ }), surface).toBeDefined() // the board is open under the row
    expect(await ui.find({ type: 'Button', key: 'live' }), surface).toBeDefined()
    await ui.press({ key: 'close' })
    await clock.settle()
    expect(await hasPart(ui, surface, 'open'), surface).toBe(true)
    await ui.unmount()
  }
})

test('compact: /routing opens the row and /routing close shuts it to the small row; the line form still sets its status text', async ($, on) => {
  const { lines, world, clock } = engine(on, { band: 'compact' })

  world.chips = CHIPS_IDLE
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await hasPart(ui, 'vscode', 'open')).toBe(true)
  await $.command.run({ command: 'routing', args: '', ...TYPED })
  await clock.settle()
  expect(await ui.find({ type: 'Button', key: 'close' })).toBeDefined()
  await $.command.run({ command: 'routing', args: 'close', ...TYPED })
  await clock.settle()
  expect(await hasPart(ui, 'vscode', 'open')).toBe(true)
  expect(await ui.find({ type: 'Button', key: 'close' })).toBeUndefined()
  expect(lines.filter(one => one !== undefined)).toEqual([])
  await ui.unmount()
})

test('the line form still sets its status text and draws no row', async ($, on) => {
  const { lines, clock } = engine(on, { band: 'line' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(lines.at(-1)).toBe('● Auto model: On · agents only · /routing')
  expect(await hasRow(ui)).toBe(false)
  await ui.unmount()
})

test('an ill-formed chips answer is left out and the rest of the row is drawn', async ($, on) => {
  const { clock } = engine(on, { band: 'compact', chips: { main: 'nope' } })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await partText(ui, 'vscode', 'open')).toBe(`[Lymbix](${HREFS.open})`)
  await ui.unmount()
})

test('compact on VS Code: words with markdown characters are escaped in the link, and the link press reaches the plugin', async ($, on) => {
  const { world, clock, calls } = engine(on, { band: 'compact' })

  world.chips = { ...CHIPS_IDLE, main: { text: 'a_b [c] `d` <e> *f* \\g', tone: 'good' } }
  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  await clock.settle()

  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await partText(ui, 'vscode', 'open')).toBe(
    '[a\\_b \\[c\\] \\`d\\` \\<e\\> \\*f\\* \\\\g](' + HREFS.open + ')',
  )

  const before = calls.length

  await ui.press({ key: 'open', link: { href: HREFS.open } })
  await clock.settle()
  expect(calls.length).toBe(before + 1)
  await ui.unmount()
})
