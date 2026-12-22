// Tests for hooks/slim.ts: when the plugin asks the router about the chat's size, and what it does with the answer.
// Run: claude plugin test .   Each hook below stands for the engine; the `process.run` one stands for
// `router.py slim`, whose own rules are checked by tests/test_slim.py.
import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

const START = { cwd: '/', surface: 'vscode', isInteractive: true } as const
const END = { answer: 'done', durationMs: 1, isAborted: false, turnId: 'T1', reason: 'answer' } as const
const QUIET = { on: true, window: 0, compact: false, why: '', text: '', instructions: '', wait_ms: 5000, idle_in_ms: 0 }
const NOW = { ...QUIET, compact: true, why: 'turn', text: 'Compacting now.', instructions: 'Keep the plan.' }

const engine = (on: On) => {
  const world = {
    start: QUIET as object | null, // the router's answers, by what it is asked
    turn: QUIET as object | null,
    idle: QUIET as object | null,
    tokens: 130_000,
    env: undefined as string | undefined,
    own: undefined as number | undefined,
    refuses: false, // a session that cannot compact
    compacting: Promise.resolve(), // the command ends when this does
  }
  const asked: string[][] = []
  const commands: { command: string; args: string }[] = []
  const toasts: string[] = []
  const clock = mock.clock(on)

  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.id', () => ({ value: 'S1' }))
  on('session.info', () => ({ value: { transcriptPath: '/chats/S1.jsonl' } }))
  on('session.model', () => ({ value: '' }))
  on('command.register', () => ({ value: { command: 'routing' } }))
  on('ui.status', () => ({ value: undefined }))
  on('turn.start', (_, e) => ({ turnId: e.turnId }))
  on('turn.complete', (_, e) => ({ text: e.answer }))
  on('settings.read', () => ({ value: world.own === undefined ? {} : { autoCompactWindow: world.own } }))
  on('env.get', () => ({ value: world.env }))
  on('env.set', (_, e) => {
    world.env = e.value

    return { value: {} }
  })
  on('session.usage', () => ({
    value: {
      startedAt: 0,
      context: { tokens: world.tokens, window: 400_000 },
      rateLimits: [],
      promptCache: { isWarm: true, ttl: '1h', expiresAt: clock.now() + 3_600_000 },
    },
  }))
  on('session.compact', () => ({ messages: [{ role: 'user', text: 'the summary', toolUses: [] }], tokensAfter: 20_000 }))
  on('ui.toast', (_, e) => {
    toasts.push(e.text)

    return { value: undefined }
  })
  on('command.run', async (_, e) => {
    if (world.refuses) {
      throw new Error('not here')
    }

    commands.push({ command: e.command, args: e.args })
    await world.compacting // a test raises the compaction's event meanwhile, as Claude Code does

    return { text: '' }
  })
  on('process.run', (_, e) => {
    const args = e.argv.slice(e.argv.findIndex(one => one.endsWith('scripts/router.py')) + 1)
    let out: object | null = { error: 'no board here' }

    if (args[0] === 'slim') {
      asked.push([...args])

      const when = args[1]?.replace('--when=', '')

      out = when === 'start' || when === 'turn' || when === 'idle' ? world[when] : { ok: true }
    }

    return {
      value: { exitCode: 0, stdout: out === null ? 'oops' : JSON.stringify(out), stderr: '', isStdoutTruncated: false, isStderrTruncated: false },
    }
  })

  const kinds = () => asked.map(one => one[1])

  return { world, asked, kinds, commands, toasts, clock }
}

test('at the start: the window the router names is set for the session, and the router hears of one already set', async ($, on) => {
  const { world, asked, clock } = engine(on)

  world.start = { ...QUIET, window: 200_000 }
  world.own = 300_000
  await $.session.start(START)
  await clock.settle()

  expect(world.env).toBe('200000')
  expect(asked[0]).toContain('--when=start')
  expect(asked[0]).toContain('--own-window=300000')
})

test('switched off in the middle of a session: the window it set is taken out again', async ($, on) => {
  const { world, clock } = engine(on)

  world.start = { ...QUIET, window: 200_000 }
  await $.session.start(START)
  await clock.settle()
  await $.turn.complete(END)
  await clock.settle()

  expect(world.env).toBeUndefined()
})

test('after an answer: a big chat is compacted once the wait is over, and what it did is noted', async ($, on) => {
  const { world, asked, commands, toasts, clock } = engine(on)

  let finish = () => {}

  world.compacting = new Promise<void>(resolve => {
    finish = resolve
  })
  world.turn = NOW
  await $.turn.complete(END)
  await clock.settle()
  expect(asked[0]).toContain('--tokens=130000')
  expect(asked[0]).toContain('--hour-cache')
  expect(commands).toEqual([])

  await clock.advance(5000)
  await clock.settle()
  expect(commands).toEqual([{ command: 'compact', args: 'Keep the plan.' }])
  expect(toasts).toEqual(['Compacting now.'])

  await $.session.compact({ trigger: 'manual', messages: [{ role: 'user', text: 'hello', toolUses: [] }] })
  finish()
  await clock.settle()
  expect(asked.at(-1)).toEqual(['slim', '--note=turn', '--tokens=130000', '--after=20000', '--json'])
})

test('the next prompt comes first: a turn that starts in the wait stops the compaction', async ($, on) => {
  const { world, commands, clock } = engine(on)

  world.turn = NOW
  await $.turn.complete(END)
  await clock.settle()
  await $.turn.start({ turnId: 'T2', text: 'go on' })
  await clock.advance(60_000)
  await clock.settle()

  expect(commands).toEqual([])
})

test("nothing is asked after a stopped turn or for a subagent's turn", async ($, on) => {
  const { kinds, clock } = engine(on)

  await $.turn.complete({ ...END, reason: 'aborted', isAborted: true })
  await $.turn.complete({ ...END, agentId: 'A1' })
  await clock.settle()

  expect(kinds()).toEqual([])
})

test('a quiet chat: asked again at the time the router named, then compacted; a new turn cancels it', async ($, on) => {
  const { world, kinds, commands, clock } = engine(on)

  world.turn = { ...QUIET, idle_in_ms: 3_300_000 }
  world.idle = { ...NOW, why: 'idle' }
  await $.turn.complete(END)
  await clock.settle()
  await $.turn.start({ turnId: 'T2', text: 'go on' })
  await clock.advance(3_300_000)
  await clock.settle()
  expect(kinds()).toEqual(['--when=turn'])

  await $.turn.complete(END)
  await clock.settle()
  await clock.advance(3_300_000)
  await clock.settle()
  await clock.advance(5000)
  await clock.settle()
  expect(kinds().filter(one => one === '--when=idle').length).toBe(1)
  expect(commands.length).toBe(1)
})

test('the size after a compaction goes with the next question, whoever started it', async ($, on) => {
  const { asked, clock } = engine(on)

  await $.session.compact({ trigger: 'manual', messages: [{ role: 'user', text: 'hello', toolUses: [] }] })
  await $.turn.complete(END)
  await clock.settle()

  expect(asked[0]).toContain('--after=20000')
})

test('a session that cannot compact, or a router that does not answer: the chat goes on', async ($, on) => {
  const { world, commands, clock } = engine(on)

  world.turn = NOW
  world.refuses = true
  await $.turn.complete(END)
  await clock.settle()
  await clock.advance(5000)
  await clock.settle()

  world.turn = null
  expect((await $.turn.complete(END)).text).toBe('done')
  await clock.settle()
  expect(commands).toEqual([])
})
