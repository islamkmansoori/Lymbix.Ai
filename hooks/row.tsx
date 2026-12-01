// The row above the prompt box: the picker, the figure, the two buttons and the project's address, and under
// it either the explainer or the live board. Every word, choice and tone drawn here is the router's
// (`router.py routing` and `router.py live`), read back from `$.state`. Drawing never runs Python.
import type { EngineInterface, RenderInput } from 'claude-code'

import type { Tone } from '../types'
import { askRouting } from './ask'
import { colorOf, drawBoard, leaveBoard, openBoard, refresh, toggleBoard } from './board'
import { hide, isOpen, openRow, see, show, shut } from './state'

const PART = 'help'
// The small row on the VS Code surface is drawn as Claude Code's own "agents" bubble: a grey filled rounded shape
// (BUBBLE, a neutral grey at 18%), no visible border line (NO_LINE), and a dot in GOOD where the router says `good`
// (the exact green of Claude's own dot); any other tone is the theme's `inactive`, dimmed. These are this surface's.
const BUBBLE = '#8080802e'
const NO_LINE = '#00000000'
const GOOD = '#89d185'
// A fixed address per bubble. It is never opened: a press is answered by the plugin, and the extension shows it as a tooltip.
const HREFS = { open: 'http://lymbix/row', agents: 'http://lymbix/live-board' } as const

// The router's words, with markdown's special characters escaped so that a word can never break the link.
const escapeWords = (words: string) => words.replace(/[\\[\]*_`<>]/g, one => `\\${one}`)

// Opens the explainer under the row. The board closes, so its asking stops too.
export async function openHelp($: EngineInterface) {
  leaveBoard()
  await show($, PART)
}

export async function toggleHelp($: EngineInterface) {
  if (await isOpen($, PART)) {
    await hide($, PART)
  } else {
    await openHelp($)
  }
}

// Closes the row (and the board's asking with it). Where the rules make it small (one status line, or two
// buttons), the small form is back.
export async function closeRow($: EngineInterface) {
  leaveBoard()
  await shut($)
  // The figure may have moved while the row was open, and agents may still be working: the asking resumes.
  void refresh($)
}

// Switches to the choice the person picked, and shows what the router said about it: why it could not, or
// the sentence it sends after a switch.
export async function pick($: EngineInterface, value: string) {
  const asked = await askRouting($, value)
  const text = asked.answer === null ? asked.trouble : asked.answer.problem || asked.answer.said

  if (text) {
    $.ui.toast(text)
  }

  // The figure and the board are the router's too, and a switch changes them.
  void refresh($)
}

// A press on the first button opens the row, as `/routing` does, and asks the router again.
async function openFromButton($: EngineInterface) {
  await openRow($)
  void refresh($)
}

// The small form of the row (`band` is `compact`, nothing open): a button for the switch, a button for the agents
// (when the router sends one) and the figure. The marks, the words and the tones are the router's. A Button in the
// VS Code extension draws its `label` and not its children, so the label is the mark and the words together, and
// the children carry the same for the terminal, with the mark in the chip's tone.
function drawSmall($: EngineInterface, e: RenderInput<'AbovePrompt'>, seen: Awaited<ReturnType<typeof see>>) {
  const { Box, Button, Markdown, Text } = $.ui.resolve(e)
  const now = seen.row.answer
  // When the call after the board's last answer failed, that answer stays: the two parts keep their place and
  // their words, the marks stand still, and the agents mark is drawn quiet, since nothing confirms it now.
  const isOld = seen.board.isStale
  const chips = seen.board.answer?.chips ?? now?.chips
  const ticker = seen.board.answer?.ticker ?? null
  const isMoving = seen.beat >= 0 && !isOld && (chips?.frames.length ?? 0) > 1
  const marks = (isMoving ? chips?.frames[seen.beat % (chips?.frames.length ?? 1)] : chips?.steady) ?? []
  const chip = (key: 'open' | 'agents', mark: string, words: string, tone: Tone, press: () => Promise<void>) => (
    <Button key={key} dimColor label={mark === '' ? words : `${mark} ${words}`} onPress={press}>
      {mark === '' ? null : <Text color={colorOf(tone)}>{mark}</Text>}
      {mark === '' ? words : ` ${words}`}
    </Button>
  )

  // VS Code: a filled bubble with the mark and the words as a text link (a Markdown draws links as borderless text).
  const bubble = (key: 'open' | 'agents', mark: string, words: string, tone: Tone, press: () => Promise<void>) => (
    <Box
      key={`bubble-${key}`}
      flexWrap="nowrap"
      alignItems="center"
      columnGap={0.5}
      paddingLeft={1}
      paddingRight={1}
      borderStyle="round"
      borderColor={NO_LINE}
      backgroundColor={BUBBLE}
    >
      {mark === '' ? null : tone === 'good' ? <Text color={GOOD}>{mark}</Text> : <Text color="inactive" dimColor>{mark}</Text>}
      <Box flexShrink={0}>
        <Markdown key={key} text={`[${escapeWords(words)}](${HREFS[key]})`} onLinkPress={() => press()} />
      </Box>
    </Box>
  )
  const make = e.surface === 'vscode' ? bubble : chip

  return (
    <Box columnGap={e.surface === 'vscode' ? 1.5 : 2} rowGap={e.surface === 'vscode' ? 0.5 : 0} alignItems="center" flexWrap="wrap">
      {chips === undefined
        ? make('open', '', now?.name ?? '', 'plain', () => openFromButton($))
        : make('open', marks[0] ?? '', chips.main.text, chips.main.tone, () => openFromButton($))}
      {chips?.agents == null
        ? null
        : make('agents', marks[1] ?? '', chips.agents.text, isOld ? 'plain' : chips.agents.tone, () => openBoard($))}
      {ticker !== null && ticker.estimate === true ? (
        <Box columnGap={1}>
          <Text color={colorOf(ticker.tone)}>{ticker.text}</Text>
          {ticker.arrow ? <Text color={colorOf(ticker.arrow_tone)}>{ticker.arrow}</Text> : null}
        </Box>
      ) : null}
    </Box>
  )
}

// Draws the row, or gives back `null` where there is nothing to draw: before the router's first answer, where
// the rules hide the row, and never over a survey (the caller sees to that).
export async function drawRow($: EngineInterface, e: RenderInput<'AbovePrompt'>) {
  const { Box, Button, Link, Select, Text } = $.ui.resolve(e)
  const seen = await see($)
  const now = seen.row.answer

  if (now === null) {
    return seen.row.trouble === '' ? null : <Text dimColor>{seen.row.trouble}</Text>
  }

  if (now.band === 'compact' && seen.open === '') {
    return drawSmall($, e, seen)
  }

  if (now.band === 'never' || (now.band === 'when_off' && now.on) || (now.band === 'line' && seen.open === '')) {
    return null
  }

  const chosen = now.choices.find(one => one.value === now.value)?.label ?? now.value
  const ticker = seen.board.answer?.ticker ?? null
  const isHelpOpen = seen.open === PART
  const isLiveOpen = seen.open === 'live'
  // A pick of the choice already shown asks nothing; so does a value the router never offered.
  const choose = async (value: string) => {
    if (value !== now.value && (value === now.flip.value || now.choices.some(one => one.value === value))) {
      await pick($, value)
    }
  }
  let switcher = null

  if (!now.can_switch) {
    // Where an older copy of the router routes, the switch cannot act: the router's reason, and no control.
    switcher = (
      <Text dimColor>
        {now.name}: {(now.on ? now.words.on : now.words.off) || chosen}. {now.why}
      </Text>
    )
  } else if (e.surface === 'mobile') {
    // A phone may draw nothing for a picker, and a hook cannot tell: words and one button there.
    switcher = (
      <Box columnGap={2} alignItems="center">
        <Text>
          {now.name}: {chosen}
        </Text>
        <Button key="flip" plain dimColor onPress={() => choose(now.flip.value)}>
          {now.flip.label}
        </Button>
      </Box>
    )
  } else {
    switcher = (
      <Select
        key="routing"
        label={`${now.name}:`}
        value={now.value}
        options={now.choices.map(one => ({ value: one.value, label: one.label }))}
        onSelect={choose}
      />
    )
  }

  return (
    <Box flexDirection="column">
      <Box columnGap={2} alignItems="center" flexWrap="wrap">
        {switcher}
        {ticker === null ? null : (
          <Box columnGap={1}>
            <Text color={colorOf(ticker.tone)}>{ticker.text}</Text>
            {ticker.arrow ? <Text color={colorOf(ticker.arrow_tone)}>{ticker.arrow}</Text> : null}
          </Box>
        )}
        <Button key="help" plain dimColor onPress={() => toggleHelp($)}>
          {isHelpOpen ? now.words.help_open : now.words.help}
        </Button>
        <Button key="live" plain dimColor onPress={() => toggleBoard($)}>
          {isLiveOpen ? now.words.live_open : now.words.live}
        </Button>
        <Link href={now.home} label={now.words.link} />
        {now.band === 'line' || now.band === 'compact' ? (
          <Button key="close" plain dimColor onPress={() => closeRow($)}>
            {now.words.close ?? now.words.help_open}
          </Button>
        ) : null}
      </Box>
      {isHelpOpen ? now.explain.map(line => <Text dimColor>{line}</Text>) : null}
      {isLiveOpen ? await drawBoard($, e, seen.board, now.words.stale) : null}
    </Box>
  )
}
