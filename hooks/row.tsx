// The row above the prompt box: the picker, the figure and the two buttons, and under
// it either the explainer (which ends with the project's address) or the live board. Every word, choice and tone drawn here is the router's
// (`router.py routing` and `router.py live`), read back from `$.state`. Drawing never runs Python.
import type { EngineInterface, RenderInput } from 'claude-code'

import type { Live, Tone } from '../types'
import { MARK, icon, svgOf, words, wordsWidth } from './art'
import { askCurrency, askPlan, askRouting } from './ask'
import { BUBBLE, GOOD, NO_LINE, colorOf, drawBoard, drawMemory, leaveBoard, openBoard, refresh, toggleBoard } from './board'
import { closeBand, hide, isOpen, openRow, see, show, shut, toggleChoices } from './state'

type Parts = ReturnType<EngineInterface['ui']['resolve']>

const PART = 'help'
// The small row on the VS Code surface is drawn as Claude Code's own "agents" bubble: a grey filled rounded shape
// (BUBBLE, a neutral grey at 18%), no visible border line (NO_LINE), and a dot in GOOD where the router says `good`
// (the exact green of Claude's own dot); any other tone is the theme's `inactive`, dimmed. The three are defined in
// `board.tsx`, which draws its tiles with the same ones.
// A fixed address per bubble. It is never opened: a press is answered by the plugin, and the extension shows it as a tooltip.
const HREFS = { open: 'http://lymbix/row', agents: 'http://lymbix/live-board' } as const

// The cold-chat line is drawn in the theme's own warning colour (presentation only: the words are the router's).
const COLD_COLOR = 'warning'

// The cold-chat line: the router's sentence, while its block says to show it and the board's answer is not old; '' for
// none. It is drawn under the row's top line while no drawer is open: a drawer is what the person asked to see, and the
// band is cut at a fixed height, so the two never take its room together.
const coldWords = (seen: Awaited<ReturnType<typeof see>>) => {
  const cold = seen.board.isStale ? undefined : seen.board.answer?.cold

  return cold !== undefined && cold.show && cold.text !== '' ? cold.text : ''
}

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
  const band = (await see($)).row.answer?.band

  if (band === 'row') {
    // The `row` form has one close control: choices first, then the drawer, then the row itself.
    if ((await closeBand($)) !== 'choices') {
      leaveBoard()
    }

    void refresh($)

    return
  }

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

// Asks the router to show the figures in the currency the person picked, says what it answered, and draws the
// figure and the board again.
export async function pickCurrency($: EngineInterface, value: string) {
  const asked = await askCurrency($, value)
  const text = asked.problem || asked.said

  if (text) {
    $.ui.toast(text)
  }

  void refresh($)
}

// Asks the router to keep the fee the person typed, says what it answered, and draws again. An empty value, and the one
// already shown, ask nothing.
export async function pickFee($: EngineInterface, value: string, shown: string) {
  const fee = value.trim()

  if (fee === '' || fee === shown) {
    return
  }

  const asked = await askPlan($, fee)
  const text = asked.problem || asked.said

  if (text) {
    $.ui.toast(text)
  }

  void refresh($)
}

// A press on the first button opens the row, as `/routing` does, and asks the router again.
async function openFromButton($: EngineInterface) {
  await openRow($)
  void refresh($)
}

// The figure: its words in their tone (bold where the tone is `good`), its arrow, and, where the router sends one,
// its detail as plain dim text. Without a detail it is the words and the arrow alone.
function figure(Box: Parts['Box'], Text: Parts['Text'], ticker: NonNullable<Live['ticker']>) {
  return (
    <Box columnGap={1}>
      <Text bold={ticker.tone === 'good'} color={colorOf(ticker.tone)}>
        {ticker.text}
      </Text>
      {ticker.arrow ? <Text color={colorOf(ticker.arrow_tone)}>{ticker.arrow}</Text> : null}
      {typeof ticker.detail === 'string' && ticker.detail !== '' ? <Text dimColor>{ticker.detail}</Text> : null}
    </Box>
  )
}

// The small form of the row (`band` is `compact`, nothing open): a button for the switch, a button for the agents
// (when the router sends one) and the figure. The marks, the words and the tones are the router's. A Button in the
// VS Code extension draws its `label` and not its children, so the label is the mark and the words together, and
// the children carry the same for the terminal, with the mark in the chip's tone.
function drawSmall($: EngineInterface, e: RenderInput<'AbovePrompt'>, seen: Awaited<ReturnType<typeof see>>) {
  const table = $.ui.resolve(e)
  const { Box, Button, Markdown, Text } = table
  const Svg = svgOf(table, e.surface)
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
  const coldText = coldWords(seen)
  const small = (
    <Box columnGap={e.surface === 'vscode' ? 1.5 : 2} rowGap={e.surface === 'vscode' ? 0.5 : 0} alignItems="center" flexWrap="wrap">
      {Svg === undefined || now === null ? null : <Svg source={MARK} alt={now.name} width={16} height={16} />}
      {chips === undefined
        ? make('open', '', now?.name ?? '', 'plain', () => openFromButton($))
        : make('open', marks[0] ?? '', chips.main.text, chips.main.tone, () => openFromButton($))}
      {chips?.agents == null
        ? null
        : make('agents', marks[1] ?? '', chips.agents.text, isOld ? 'plain' : chips.agents.tone, () => openBoard($))}
      {ticker !== null && ticker.estimate === true ? (
        figure(Box, Text, ticker)
      ) : null}
    </Box>
  )

  return coldText === '' ? (
    small
  ) : (
    <Box flexDirection="column">
      {small}
      <Text key="cold-line" color={COLD_COLOR}>
        {coldText}
      </Text>
    </Box>
  )
}

// Draws the row, or gives back `null` where there is nothing to draw: before the router's first answer, where
// the rules hide the row, and never over a survey (the caller sees to that).
export async function drawRow($: EngineInterface, e: RenderInput<'AbovePrompt'>) {
  const table = $.ui.resolve(e)
  const { Box, Button, Link, Select, Text } = table
  const Svg = svgOf(table, e.surface)
  const seen = await see($)
  const now = seen.row.answer

  if (now === null) {
    return seen.row.trouble === '' ? null : <Text dimColor>{seen.row.trouble}</Text>
  }

  if (now.band === 'row') {
    return drawBand($, e, seen)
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
  const money = now.currency
  // A currency is set once, so its picker is one level down: on the explainer's last line, and nowhere else. Not on
  // a phone, which may draw nothing for a picker. Every word is the router's.
  const currency =
    money === undefined || e.surface === 'mobile' ? null : (
      <Box columnGap={1} alignItems="center">
        <Select
          key="currency"
          label="Currency:"
          value={money.value}
          options={money.choices.map(one => ({ value: one.value, label: one.label }))}
          onSelect={async (value: string) => {
            if (value !== money.value && money.choices.some(one => one.value === value)) {
              await pickCurrency($, value)
            }
          }}
        />
        {money.note === '' ? null : <Text dimColor>{money.note}</Text>}
      </Box>
    )
  // The explainer: the router's labelled points where it sends them (the label bold, the words after it in the normal
  // color; a point with no label is plain dim text), else its plain lines, dim. The last line is the currency list
  // and its note (where there is one to draw), then the project's link.
  const points = now.about !== undefined && now.about.length > 0 ? now.about : null
  const explainer = !isHelpOpen ? null : (
    <Box flexDirection="column">
      {points === null
        ? now.explain.map(line => <Text dimColor>{line}</Text>)
        : points.map(one => {
            const words =
              one.label === '' ? (
                <Text dimColor>{one.text}</Text>
              ) : (
                <Text>
                  <Text bold>{one.label}</Text> {one.text}
                </Text>
              )
            const picture = one.icon === undefined ? '' : icon(one.icon)

            // A picture before the point, where the surface has one; the words still wrap beside it.
            return Svg === undefined || picture === '' ? (
              words
            ) : (
              <Box columnGap={1}>
                <Svg source={picture} alt={one.label || one.icon || ''} width={14} height={14} />
                <Box flexShrink={1}>{words}</Box>
              </Box>
            )
          })}
      <Box columnGap={2} alignItems="center" flexWrap="wrap">
        {currency}
        <Link href={now.home} label={now.words.link} />
      </Box>
    </Box>
  )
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
        {Svg === undefined ? null : <Svg source={MARK} alt={now.name} width={16} height={16} />}
        {switcher}
        {ticker === null ? null : figure(Box, Text, ticker)}
        <Button key="help" plain dimColor onPress={() => toggleHelp($)}>
          {isHelpOpen ? now.words.help_open : now.words.help}
        </Button>
        <Button key="live" plain dimColor onPress={() => toggleBoard($)}>
          {isLiveOpen ? now.words.live_open : now.words.live}
        </Button>
        {now.band === 'line' || now.band === 'compact' ? (
          <Button key="close" plain dimColor onPress={() => closeRow($)}>
            {now.words.close ?? now.words.help_open}
          </Button>
        ) : null}
      </Box>
      {coldWords(seen) === '' || isHelpOpen || isLiveOpen ? null : (
        <Text key="cold-line" color={COLD_COLOR}>
          {coldWords(seen)}
        </Text>
      )}
      {explainer}
      {isLiveOpen ? await drawBoard($, e, seen.board, now.words.stale) : null}
    </Box>
  )
}

// ---- the `row` form: one horizontal row with a drawer under it ----

const HAIRLINE = 'promptBorder'
const DOT = '·'
// The mark of the switch's choices, in the router's words.
const CARET = '\u25BE'

// Draws the `row` form: the mark, the name, the switch, the agents' activity on the left; the figure, What is this?,
// Live and Close on the right; and under it the drawer that is open, each starting with a hairline. Every word is
// the router's; where a newer word is missing the older one stands.
async function drawBand($: EngineInterface, e: RenderInput<'AbovePrompt'>, seen: Awaited<ReturnType<typeof see>>) {
  const table = $.ui.resolve(e)
  const { Box, Button, Input, Link, Select, Text } = table
  const Svg = svgOf(table, e.surface)
  const now = seen.row.answer

  if (now === null) {
    return null
  }

  const chosen = now.choices.find(one => one.value === now.value)?.label ?? now.value
  const live = seen.board.isStale ? null : seen.board.answer
  const isHelpOpen = seen.open === PART
  const isLiveOpen = seen.open === 'live'
  const isMemoryOpen = seen.open === 'memory'
  const wordsOf = now.words
  const mark = Svg === undefined ? null : <Svg source={MARK} alt={now.name} width={20} height={20} />

  const coldText = coldWords(seen)
  const coldLine =
    coldText === '' ? null : (
      <Text key="cold-line" color={COLD_COLOR}>
        {coldText}
      </Text>
    )

  // A row that is folded away: the mark, what it says, and the button that brings it back; the cold-chat line under it.
  if (seen.folded) {
    const shown = (
      <Box columnGap={1} alignItems="center">
        {Svg === undefined ? null : <Svg source={MARK} alt={now.name} width={16} height={16} />}
        <Text dimColor>{wordsOf.hidden ?? ''}</Text>
        <Button key="show" plain dimColor onPress={() => openRow($).then(() => refresh($))}>
          {wordsOf.show ?? ''}
        </Button>
      </Box>
    )

    return coldLine === null ? (
      shown
    ) : (
      <Box flexDirection="column" rowGap={0.08}>
        {shown}
        {coldLine}
      </Box>
    )
  }

  const choose = async (value: string) => {
    await closeBand($) // the choices close, whatever is picked
    if (value !== now.value && (value === now.flip.value || now.choices.some(one => one.value === value))) {
      await pick($, value)
    }
  }
  const shortWord = (now.on ? wordsOf.on_short : wordsOf.off_short) ?? (now.on ? wordsOf.on : wordsOf.off) ?? chosen
  // The switch, as the parts of the left group's one row (no box of its own, so every part sits in the same line).
  let switcher: JSX.Element[] = []

  if (!now.can_switch) {
    switcher = [
      <Text dimColor>
        {now.name}: {(now.on ? wordsOf.on : wordsOf.off) || chosen}. {now.why}
      </Text>,
    ]
  } else if (seen.choosing) {
    switcher = now.choices.map(one =>
      one.value === now.value ? (
        <Button key={`mode-${one.value}`} variant="primary" onPress={() => choose(one.value)}>
          {one.label}
        </Button>
      ) : (
        <Button key={`mode-${one.value}`} plain dimColor onPress={() => choose(one.value)}>
          {one.label}
        </Button>
      ),
    )
  } else {
    switcher = [
      ...(Svg === undefined
        ? []
        : [<Svg source={icon(now.on ? 'shield' : 'pause')} alt={wordsOf.mode ?? shortWord} width={14} height={14} />]),
      <Button key="mode" plain dimColor onPress={() => toggleChoices($)}>
        {`${shortWord} ${CARET}`}
      </Button>,
    ]
  }

  // The agents' activity: the board's when it has one and is not old, else the row's.
  const activity = live?.activity ?? now.activity
  // The figure: the board's when it has one and is not old, else the row's.
  const ticker = live?.ticker ?? now.figure ?? null
  const hasDetail = ticker !== null && typeof ticker.detail === 'string' && ticker.detail !== ''
  const figureColor = ticker === null ? undefined : ticker.tone === 'plain' ? undefined : colorOf(ticker.tone)
  const figureBox =
    ticker === null ? null : (
      <Box columnGap={1} alignItems="center">
        <Text bold={ticker.tone === 'good'} color={figureColor}>
          {ticker.text}
        </Text>
        {ticker.arrow ? <Text color={colorOf(ticker.arrow_tone)}>{ticker.arrow}</Text> : null}
        {!hasDetail || ticker.detail === undefined ? null : Svg !== undefined && e.surface === 'vscode' ? (
          <Svg source={words(ticker.detail)} alt={ticker.detail} width={wordsWidth(ticker.detail)} height={16} />
        ) : (
          <Text dimColor>{ticker.detail}</Text>
        )}
      </Box>
    )

  const money = now.currency
  const currency =
    money === undefined || e.surface === 'mobile' ? null : (
      <Select
        key="currency"
        label="Currency:"
        value={money.value}
        options={money.choices.map(one => ({ value: one.value, label: one.label }))}
        onSelect={async (value: string) => {
          if (value !== money.value && money.choices.some(one => one.value === value)) {
            await pickCurrency($, value)
          }
        }}
      />
    )
  // The fee field: the plan's monthly fee as plain digits, typed once. Not on a phone.
  const plan = now.plan
  const shownFee = plan === undefined || !plan.is_set ? '' : String(plan.fee).replace(/\.0+$/, '')
  const feeField =
    plan === undefined || e.surface === 'mobile' ? null : (
      <Input
        key="fee"
        label={plan.label}
        placeholder={plan.placeholder}
        value={shownFee}
        submitLabel={plan.save}
        onSubmit={(value: string) => {
          void pickFee($, value, shownFee)
        }}
      />
    )
  // The currency's rate note: at the end of the note's line, or on a line of its own where there is no note.
  const aboutNote = typeof now.about_note === 'string' ? now.about_note : ''
  const rateNote = money === undefined || e.surface === 'mobile' ? '' : money.note
  const hairline = <Box width="100%" height={0.06} backgroundColor={HAIRLINE} />
  const sections = now.about !== undefined && now.about.length > 0 ? now.about : null
  const grid = sections?.filter(one => one.label !== '') ?? []
  const loose = sections?.filter(one => one.label === '') ?? []
  const explainer = !isHelpOpen ? null : (
    <Box flexDirection="column" rowGap={0.08}>
      {hairline}
      {sections === null ? (
        now.explain.map(line => <Text dimColor>{line}</Text>)
      ) : (
        <Box flexWrap="wrap" columnGap={2} rowGap={0.3}>
          {grid.map(one => {
            const picture = one.icon === undefined ? '' : icon(one.icon)

            return (
              <Box width="48%" minWidth={26} flexDirection="column">
                <Box columnGap={1} alignItems="center" flexWrap="nowrap">
                  {Svg === undefined || picture === '' ? null : (
                    <Svg source={picture} alt={one.label} width={14} height={14} />
                  )}
                  <Text bold>{one.label}</Text>
                </Box>
                <Text dimColor>{one.text}</Text>
              </Box>
            )
          })}
        </Box>
      )}
      {loose.map(one => (
        <Text dimColor>{one.text}</Text>
      ))}
      {aboutNote === '' && rateNote === '' ? null : (
        <Box columnGap={1} flexWrap="wrap">
          {aboutNote === '' ? null : <Text dimColor>{aboutNote}</Text>}
          {rateNote === '' ? null : <Text dimColor>{rateNote}</Text>}
        </Box>
      )}
      <Box justifyContent="space-between" alignItems="center" flexWrap="wrap" columnGap={2}>
        {currency ?? (feeField === null ? <Box /> : null)}
        {feeField}
        <Link href={now.home} label={wordsOf.link} />
      </Box>
    </Box>
  )

  return (
    <Box flexDirection="column" rowGap={0.08}>
      <Box justifyContent="space-between" alignItems="center" flexWrap="wrap" columnGap={2}>
        <Box columnGap={1} alignItems="center" flexWrap="nowrap">
          {mark}
          <Text bold>{now.name}</Text>
          <Text dimColor>{DOT}</Text>
          {switcher}
          {activity === undefined ? null : <Text dimColor>{DOT}</Text>}
          {activity === undefined ? null : activity.tone === 'good' ? (
            <Text color="success">{activity.text}</Text>
          ) : (
            <Text dimColor>{activity.text}</Text>
          )}
        </Box>
        <Box columnGap={1} alignItems="center">
          {figureBox}
          <Text dimColor>|</Text>
          {isHelpOpen ? (
            <Button key="help" variant="primary" onPress={() => toggleHelp($)}>
              {wordsOf.help_open}
            </Button>
          ) : (
            <Button key="help" plain dimColor onPress={() => toggleHelp($)}>
              {wordsOf.help}
            </Button>
          )}
          {Svg === undefined ? null : <Svg source={icon('pulse')} alt={wordsOf.live} width={14} height={14} />}
          {isLiveOpen ? (
            <Button key="live" variant="primary" onPress={() => toggleBoard($)}>
              {wordsOf.live_open}
            </Button>
          ) : (
            <Button key="live" dimColor onPress={() => toggleBoard($)}>
              {wordsOf.live}
            </Button>
          )}
          <Button key="close" dimColor role="dismiss" onPress={() => closeRow($)}>
            {wordsOf.close ?? wordsOf.help_open}
          </Button>
        </Box>
      </Box>
      {isHelpOpen || isLiveOpen || isMemoryOpen ? null : coldLine}
      {explainer}
      {isLiveOpen ? (
        <Box flexDirection="column" rowGap={0.08}>
          {hairline}
          {await drawBoard($, e, seen.board, wordsOf.stale, true, wordsOf.report)}
        </Box>
      ) : null}
      {isMemoryOpen ? (
        <Box flexDirection="column" rowGap={0.08}>
          {hairline}
          {drawMemory($, e, seen.board, seen.board.answer?.board.memory?.back)}
        </Box>
      ) : null}
    </Box>
  )
}
