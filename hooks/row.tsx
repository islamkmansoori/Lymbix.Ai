// The row above the prompt box: the picker, the figure, the two buttons and the project's address, and under
// it either the explainer or the live board. Every word, choice and tone drawn here is the router's
// (`router.py routing` and `router.py live`), read back from `$.state`. Drawing never runs Python.
import type { EngineInterface, RenderInput } from 'claude-code'

import { askRouting } from './ask'
import { colorOf, drawBoard, leaveBoard, refresh, toggleBoard } from './board'
import { hide, isOpen, see, show, shut } from './state'

const PART = 'help'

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

// Closes the row (and the board's asking with it). Where the rules make it one status line, that line is back.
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

// Draws the row, or gives back `null` where there is nothing to draw: before the router's first answer, where
// the rules hide the row, and never over a survey (the caller sees to that).
export async function drawRow($: EngineInterface, e: RenderInput<'AbovePrompt'>) {
  const { Box, Button, Link, Select, Text } = $.ui.resolve(e)
  const seen = await see($)
  const now = seen.row.answer

  if (now === null) {
    return seen.row.trouble === '' ? null : <Text dimColor>{seen.row.trouble}</Text>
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
        {now.band === 'line' ? (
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
