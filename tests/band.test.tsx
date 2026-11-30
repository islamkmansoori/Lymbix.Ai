// Tests for hooks/band.tsx, the row above the prompt box. Run: claude plugin test .
// Nothing sits beneath the plugin here: each hook below stands for the engine, and the `process.run` one stands
// for `scripts/router.py routing`, whose own behaviour tests/test_router.py checks.
import { expect, test } from 'claude-code/testing'
import type { On } from 'claude-code'

const SURFACES = ['terminal', 'desktop', 'vscode', 'mobile'] as const

const BAND = {
  plugin: 'model-effort-router',
  component: 'AbovePrompt',
  props: {
    hasSurvey: false,
    isCollapsed: false,
    isWorking: false,
    maxRows: 10,
    bodyColumns: 60,
    scroll: { offset: 0, bodyRows: 9 },
    view: {},
  },
} as const

// A slash command as a person types it at the prompt.
const TYPED = { origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 80 } } as const

type Answer = {
  on: boolean
  where: string
  by: string
  can_switch: boolean
  why: string
  band: string
  last: { chosen: string; time: string } | null
  count: number
}

const ran = (exitCode: number, stdout: string) => ({
  exitCode,
  stdout,
  stderr: '',
  isStdoutTruncated: false,
  isStderrTruncated: false,
})

// Stands for the engine and for the router: answers every call the band makes, and remembers them.
const engine = (on: On, first: Partial<Answer> = {}, hasPython = true) => {
  const calls: string[][] = []
  const toasts: string[] = []
  let answer: Answer = {
    on: true,
    where: 'default',
    by: 'plugin',
    can_switch: true,
    why: '',
    band: 'always',
    last: null,
    count: 0,
    ...first,
  }

  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'S1' }))
  on('command.register', () => ({ value: { command: 'routing' } }))
  on('ui.invalidate', () => ({ value: undefined }))
  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('process.run', (_, e) => {
    const args = e.argv.slice(e.argv.indexOf('routing') + 1)
    calls.push([...args])

    if (!hasPython) {
      return { value: ran(127, '') }
    }

    if (args.includes('off')) {
      answer = { ...answer, on: false, where: 'switch' }
    }

    if (args.includes('on')) {
      answer = { ...answer, on: true, where: 'default' }
    }

    return {
      value: ran(
        0,
        args.includes('--json')
          ? JSON.stringify({ ...answer, ok: true, problem: '' })
          : `Automatic routing: ${answer.on ? 'ON' : 'OFF'} in this folder. Switch: \`routing ${answer.on ? 'off' : 'on'}\`.`,
      ),
    }
  })

  return { calls, toasts }
}

test('the row says routing is on, and its button switches it off and on, on every surface', async ($, on) => {
  const { calls, toasts } = engine(on)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    let ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Text', text: /Automatic routing/ }))?.text).toContain('Automatic routing: on')
    expect((await ui.find({ type: 'Button' }))?.props.label).toBe('Turn off')
    await ui.press({ key: 'switch' })
    await ui.unmount()

    ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ type: 'Text', text: /Automatic routing/ }))?.text).toContain(
      'Automatic routing: off in this folder',
    )
    expect((await ui.find({ type: 'Button' }))?.props.label).toBe('Turn on')
    await ui.press({ key: 'switch' })
    await ui.unmount()
  }

  expect(calls.filter(c => c[0] === 'off').length).toBe(SURFACES.length)
  expect(calls.filter(c => c[0] === 'on').length).toBe(SURFACES.length)
  expect(calls.every(c => c.includes('--json') && c.includes('S1'))).toBe(true)
  expect(toasts.length).toBe(SURFACES.length * 2)
  expect(toasts[0]).toContain('off in this folder')
})

test('the row shows what the router chose for the last subagent of this session', async ($, on) => {
  engine(on, { last: { chosen: 'sonnet/medium', time: '2026-11-30T07:08:43' }, count: 3 })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect((await ui.find({ type: 'Text', text: /Automatic routing/ }))?.text).toContain(
    'last subagent: sonnet/medium',
  )
  await ui.unmount()
})

test('with no Python the row says routing is not working, and has no button', async ($, on) => {
  engine(on, {}, false)

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })

  for (const surface of SURFACES) {
    const ui = await $.ui.mount({ ...BAND, surface })

    expect((await ui.find({ type: 'Text', text: /Automatic routing/ }))?.text).toContain('not working')
    expect(await ui.find({ type: 'Button' })).toBeUndefined()
    await ui.unmount()
  }
})

test('where an older copy routes, the row gives the reason and no button', async ($, on) => {
  engine(on, { by: 'project', can_switch: false, why: 'Run `share` to update it.' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect((await ui.find({ type: 'Text', text: /Automatic routing/ }))?.text).toContain('Run `share` to update it.')
  expect(await ui.find({ type: 'Button' })).toBeUndefined()
  await ui.unmount()
})

test('a rules file can hide the row: never, or only while routing is on', async ($, on) => {
  engine(on, { band: 'when_off' })

  await $.session.start({ cwd: '/', surface: 'vscode', isInteractive: true })
  let ui = await $.ui.mount({ ...BAND, surface: 'vscode' })

  expect(await ui.find({ type: 'Text', text: /Automatic routing/ })).toBeUndefined()
  await ui.unmount()

  await $.command.run({ command: 'routing', args: 'off', ...TYPED })
  ui = await $.ui.mount({ ...BAND, surface: 'vscode' })
  expect((await ui.find({ type: 'Button' }))?.props.label).toBe('Turn on')
  await ui.unmount()
})

test('/routing off and /routing on run the router and answer in its words', async ($, on) => {
  const { calls } = engine(on)

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const off = await $.command.run({ command: 'routing', args: ' off ', ...TYPED })
  const state = await $.command.run({ command: 'routing', args: '', ...TYPED })
  const wrong = await $.command.run({ command: 'routing', args: 'maybe', ...TYPED })

  expect(off).toEqual({ text: 'Automatic routing: OFF in this folder. Switch: `/routing on`.' })
  expect(state).toEqual({ text: 'Automatic routing: OFF in this folder. Switch: `/routing on`.' })
  expect(wrong).toEqual({ text: 'Use /routing, /routing off or /routing on.' })
  expect(calls.some(c => c.length === 1 && c[0] === 'off')).toBe(true)
})
