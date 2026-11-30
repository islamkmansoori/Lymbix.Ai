// The row above the prompt box in Claude Code: it says whether automatic routing is on in this folder, and one
// button switches it. `/routing`, `/routing off` and `/routing on` do the same from the keyboard.
//
// This file draws and asks. It holds no rule and makes no decision: every answer comes from
// `scripts/router.py routing`, which it runs, so the row, the command line and the hook cannot disagree.
// Claude Code versions that do not load a hooks module ignore this file; the router routes there as before.
import type { EngineInterface, Register } from 'claude-code'

type Routing = {
  on: boolean
  where: string
  by: string
  can_switch: boolean
  why: string
  band: string
  last: { chosen: string; time: string } | null
  count: number
  problem?: string
  error?: string
}

const PYTHONS: readonly (readonly string[])[] = [['python3'], ['python'], ['py', '-3']]
const NO_PYTHON = 'Python 3.9 or later was not found, so subagents are not routed.'

let state: Routing | null = null // what the router last answered; null until it has
let trouble = '' // why the router could not be asked, in words for the row
let python: readonly string[] | null = null
let session = ''

// Runs `router.py routing ...` with the first Python that answers. Never throws.
const run = async ($: EngineInterface, args: readonly string[]) => {
  const script = `${$.plugin.root}/scripts/router.py`

  for (const py of python ? [python] : PYTHONS) {
    try {
      const ran = await $.process.run([...py, '-I', script, 'routing', ...args], { timeoutMs: 10000 })

      if (ran.exitCode <= 2 && ran.stdout.trim() !== '') {
        python = py

        return ran.stdout
      }
    } catch {
      // this Python is not here, or it did not answer in time: try the next one
    }
  }

  return null
}

// Asks the router how things stand here, after switching when `change` is given, and redraws the row.
const ask = async ($: EngineInterface, change?: 'on' | 'off') => {
  const out = await run($, [...(change ? [change] : []), '--json', ...(session ? ['--session', session] : [])])

  try {
    const answer: Routing | null = out === null ? null : JSON.parse(out)

    state = answer && answer.error === undefined ? answer : null
    trouble = answer === null ? NO_PYTHON : (answer.error ?? '')
  } catch {
    state = null
    trouble = 'The router did not answer. `status` says why.'
  }

  $.ui.invalidate('ui.render')
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      session = await $.session.id()
      await $.command.register({
        name: 'routing',
        description: 'Automatic model routing in this folder: /routing, /routing off, /routing on',
        argumentHint: '[on|off]',
      })
    } catch {
      // the row still works without the command
    }

    await ask($)

    return next(e)
  })

  on('command.run', { command: 'routing' }, async ($, e) => {
    const word = e.args.trim().toLowerCase()

    if (word !== '' && word !== 'on' && word !== 'off') {
      return { text: 'Use /routing, /routing off or /routing on.' }
    }

    const out = await run($, word === '' ? [] : [word])

    await ask($)

    // The router names its own command line (`routing off`); here the person types a slash command.
    return { text: out === null ? NO_PYTHON : out.trim().replace(/`routing (on|off)`/g, '`/routing $1`') }
  })

  // A subagent has run: show what the router chose for it.
  on('tool.call', { tool: 'Agent' }, async ($, e, next) => {
    const ran = await next(e)

    void ask($)

    return ran
  }).catch(($, e, next) => next(e))

  // The switch may have been used from a terminal meanwhile.
  on('turn.complete', async ($, e, next) => {
    void ask($)

    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, ($, e, next) => {
    if (e.props.hasSurvey) {
      return next(e)
    }

    const { Box, Button, Text } = $.ui.resolve(e)

    if (state === null) {
      return trouble === '' ? next(e) : <Text dimColor>Automatic routing: not working. {trouble}</Text>
    }

    if (state.band === 'never' || (state.band === 'when_off' && state.on)) {
      return next(e)
    }

    const isOn = state.on
    const from =
      state.where === 'project'
        ? " (the project's rules file says so)"
        : state.where === 'machine'
          ? " (this machine's rules file says so)"
          : ''
    const words = isOn
      ? `Automatic routing: on${state.last ? ` · last subagent: ${state.last.chosen}` : ''}`
      : `Automatic routing: off in this folder${from}`

    if (!state.can_switch) {
      return (
        <Text dimColor>
          {words}. {state.why}
        </Text>
      )
    }

    return (
      <Box>
        <Text dimColor={isOn}>{words} </Text>
        <Button
          key="switch"
          label={isOn ? 'Turn off' : 'Turn on'}
          onPress={async () => {
            await ask($, isOn ? 'off' : 'on')
            $.ui.toast(
              state?.problem ||
                (isOn
                  ? "Automatic routing is off in this folder. Subagents run on the session's own model."
                  : 'Automatic routing is on in this folder.'),
            )
          }}
        />
      </Box>
    )
  })
}
