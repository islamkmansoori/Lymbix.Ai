// The row above the prompt box in Claude Code. It says that routing is on for agents only, shows what the
// router estimates it saved in this chat, explains itself ("What is this?") and opens a live board ("Live").
// `/routing`, `/routing off`, `/routing on`, `/routing help` and `/routing live` do the same from the keyboard.
// The router's rules say how it looks while it is closed (`band.show`): `compact`, the shipped default, is two
// small buttons (the switch, and the agents, which opens the live board) and the figure; `line` is one small
// status line; `always` is the whole row; `when_off` and `never` hide it. In `compact` and `line`, `/routing` opens
// the whole row, and its Close button or `/routing close` shuts it to the small form again.
//
// This is the entry file: every hook is registered here, and what each one does is in the files beside it
// (`state.ts` keeps, `ask.ts` asks, `row.tsx` and `board.tsx` draw, `slim.ts` keeps a long chat small). They hold no
// rule, no price, no model name and no wording of a figure, and they make no decision: every answer comes from
// `scripts/router.py routing` and `scripts/router.py live`, which they run, so the row, the command line and
// the hook cannot disagree. They never change a tool call or a request.
// The figure may carry a second, quieter piece (`detail`), and the explainer may come as labelled points (`about`);
// both are the router's words, drawn as they came, and an older router that sends neither is drawn as before.
// The open row also has a picker for the currency of the figures (`currency` of the router's answer, its words and
// its rate); the router converts every money string, so a pick only asks `router.py currency` and draws again.
// Claude Code versions that do not load a hooks module ignore these files; the router routes there as before.
import type { Register } from 'claude-code'

import { askRouting, explainText, liveText, routingText } from './ask'
import { openBoard, refresh, refreshSoon } from './board'
import { closeRow, drawRow, openHelp } from './row'
import { openRow } from './state'
import { slimCompacted, slimStart, slimTurnEnded, slimTurnStarted } from './slim'

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    try {
      await $.command.register({
        name: 'routing',
        description:
          'Automatic model routing in this folder: /routing, /routing off, /routing on, /routing help, /routing live, /routing close',
        argumentHint: '[on|off|help|live|close]',
      })
    } catch {
      // the row still works without the command
    }

    // The first prompt waits for this hook: the row's first answer is waited for two seconds and no longer.
    await Promise.race([refresh($), $.clock.sleep(2000).catch(() => undefined)])
    void slimStart($)

    return next(e)
  })

  on('command.run', { command: 'routing' }, async ($, e) => {
    const word = e.args.trim().toLowerCase()

    if (word === 'help') {
      const text = await explainText($)

      await askRouting($)
      await openHelp($)

      return { text }
    }

    if (word === 'live') {
      const text = await liveText($)

      await openBoard($)

      return { text }
    }

    if (word === 'close') {
      await closeRow($)

      return { text: await routingText($) }
    }

    if (word !== '' && word !== 'on' && word !== 'off') {
      // A word nobody knows switches nothing. The router's own line of the words it takes is the answer; where
      // it sent none, how routing stands.
      const usage = (await askRouting($)).answer?.words.usage

      return { text: usage || (await routingText($)) }
    }

    const text = await routingText($, word === '' ? undefined : word)

    await refresh($)
    // Where the row is a small form while closed (`line` or `compact`), the plain command opens it.
    await openRow($)

    return { text }
  })

  // An agent starts and ends: the board follows it. The call itself is passed on untouched, whatever happens here.
  on('tool.call', { tool: 'Agent' }, async ($, e, next) => {
    void refreshSoon($)

    const ran = await next(e)

    void refresh($)

    return ran
  }).catch(($, e, next) => next(e))

  // The chat's own turns and compactions, for `slim.ts`: a subagent's are not the chat's.
  on('turn.start', async ($, e, next) => {
    if (e.agentId === undefined) {
      slimTurnStarted()
    }

    return next(e)
  })

  on('session.compact', async ($, e, next) => {
    const done = await next(e)

    if (e.agentId === undefined && e.trigger !== 'precompute' && done.skip === undefined) {
      slimCompacted(done.tokensAfter)
    }

    return done
  })

  // A turn ended: the agents' numbers moved, and the switch may have been used from a terminal meanwhile.
  on('turn.complete', async ($, e, next) => {
    void refresh($)

    if (e.agentId === undefined) {
      void slimTurnEnded($, e.reason === 'answer')
    }

    return next(e)
  })

  on('ui.render', { component: 'AbovePrompt' }, async ($, e, next) => {
    if (e.props.hasSurvey) {
      return next(e)
    }

    return (await drawRow($, e)) ?? next(e)
  })
}
