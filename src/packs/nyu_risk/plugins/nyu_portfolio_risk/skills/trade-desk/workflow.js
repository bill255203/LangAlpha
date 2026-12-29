export const meta = { name: 'trade-desk', description: 'The trader proposes one trade, the risk manager reviews it against the limits, fixed checks follow; returns a simulated fill for a person to approve' }

// Runs on the server: it dispatches the two subagents and checks their
// answers, but it can call no tool and ask no one. The main agent puts the
// fill it returns to the person (approve_simulated_fill) and records it.

const a = args || {}
if (!a.portfolio || !a.symbol) {
  throw new Error('trade-desk needs params.portfolio and params.symbol')
}
const book = String(a.portfolio).trim().toLowerCase()
const symbol = String(a.symbol).trim().toUpperCase()
const idea = a.idea ? String(a.idea) : ''
const horizon = a.horizon ? String(a.horizon) : '2-8 weeks'

const proposalSchema = {
  type: 'object',
  properties: {
    decision: { type: 'string', enum: ['buy', 'sell', 'no_trade'] },
    symbol: { type: 'string' },
    instrument_type: { type: 'string', enum: ['equity', 'etf'] },
    quantity: { type: 'number', description: 'whole shares, unsigned; 0 for no_trade' },
    entry: { type: 'number', description: 'last close used as the simulated fill price' },
    stop: { type: 'number' },
    theme: { type: 'string', description: "the name's theme tag for the theme limit; empty if unknown" },
    thesis: { type: 'string' },
    invalidated_if: { type: 'string' },
    sizing: { type: 'object', description: 'the sizing numbers used and where they came from' },
    limits_decision: { type: 'string', enum: ['ok', 'warn', 'block', 'unchecked'] },
    sources: { type: 'array', items: { type: 'string' } },
  },
  required: ['decision', 'symbol', 'quantity', 'entry', 'thesis'],
}

const reviewSchema = {
  type: 'object',
  properties: {
    decision: { type: 'string', enum: ['approve', 'resize', 'reject'] },
    quantity: { type: 'number', description: 'whole shares, unsigned, that the review lets through; 0 on reject' },
    limits_decision: { type: 'string', enum: ['ok', 'warn', 'block'], description: "check_limits' verdict on the quantity let through" },
    before: { type: 'array', items: { type: 'object' }, description: "check_limits 'now' rows" },
    after: { type: 'array', items: { type: 'object' }, description: "check_limits 'after' rows for the quantity let through" },
    reasons: { type: 'array', items: { type: 'string' } },
    warnings: { type: 'array', items: { type: 'string' } },
  },
  required: ['decision', 'quantity', 'limits_decision', 'reasons'],
}

phase('Propose')
const proposal = await agent(
  `Write a trade proposal for ${symbol} in the book "${book}" (horizon ${horizon}).` +
  (idea ? ` The person's idea: ${idea}.` : '') +
  ` Follow your trade-proposal skill: size it with quantkit.trade_plan using the book's nav and` +
  ` sizing from check_limits("${book}"), then check it with check_limits("${book}", symbol, signed quantity, price=entry, theme).` +
  ` If it is blocked, resize to the largest whole quantity that is not blocked, or answer no_trade.` +
  ` Never place, stage or draft an order. Answer only with the JSON asked for.`,
  { agentType: 'trader', label: `trader ${symbol}`, phase: 'Propose', schema: proposalSchema },
)
if (proposal === null) {
  return { status: 'failed', stage: 'propose', note: 'The trader returned nothing. There is nothing to approve.' }
}
if (proposal.decision === 'no_trade' || !(proposal.quantity > 0)) {
  return { status: 'no_trade', proposal }
}
if (String(proposal.symbol).trim().toUpperCase() !== symbol) {
  return { status: 'failed', stage: 'propose', note: `The trader proposed ${proposal.symbol}, not ${symbol}.`, proposal }
}
if (!(proposal.entry > 0)) {
  return { status: 'failed', stage: 'propose', note: 'The proposal has no entry price.', proposal }
}
const sign = proposal.decision === 'buy' ? 1 : -1
const proposed = Math.round(proposal.quantity)
const type = proposal.instrument_type || 'equity'
const theme = proposal.theme || ''
log(`Proposal: ${proposal.decision} ${proposed} ${symbol} at ${proposal.entry}`)

phase('Review')
const review = await agent(
  `Review this proposed trade for the book "${book}" against its risk limits. Proposal (JSON): ` +
  JSON.stringify(proposal) +
  `\nCall check_limits(portfolio="${book}", symbol="${symbol}", quantity=${sign * proposed}, price=${proposal.entry},` +
  ` instrument_type="${type}", theme="${theme}") and quote its verdict.` +
  ` approve: the verdict is ok or warn at the proposed ${proposed} shares; give quantity ${proposed}.` +
  ` resize: it is block; find the largest whole quantity below ${proposed} whose verdict is ok or warn by calling check_limits again, and give it.` +
  ` reject: no quantity passes, or the trade adds risk the book should not take (say why).` +
  ` Return before (check_limits now rows) and after (after rows at the quantity you let through), limits_decision for that quantity,` +
  ` and every warning. Quantity is unsigned. Never raise the size, never place an order. Answer only with the JSON asked for.`,
  { agentType: 'risk-manager', label: `risk review ${symbol}`, phase: 'Review', schema: reviewSchema },
)
if (review === null) {
  return { status: 'failed', stage: 'review', note: 'The risk manager returned nothing. Nothing goes to the person unreviewed.', proposal }
}

phase('Checks')
// Fixed checks on the two answers; no model judgement here.
if (review.decision === 'reject') {
  return { status: 'rejected', proposal, review }
}
const problems = []
const qty = Math.round(review.quantity)
if (!(qty > 0)) problems.push('the review let no quantity through')
if (qty > proposed) problems.push('the review may keep or cut the size, never raise it')
if (review.decision === 'approve' && qty !== proposed) problems.push('approve must keep the proposed quantity')
if (review.decision === 'resize' && qty === proposed) problems.push('resize must change the quantity')
if (review.limits_decision === 'block') problems.push('the limits check says block at the quantity let through')
if (problems.length > 0) {
  return { status: 'failed_checks', problems, proposal, review }
}

return {
  status: 'awaiting_approval',
  fill: { portfolio: book, symbol, instrument_type: type, quantity: sign * qty, price: proposal.entry },
  theme,
  risk_decision: review.limits_decision,
  resized: qty !== proposed,
  proposal,
  review,
  next: 'Main agent: run check_limits on this fill yourself, then ask the person with approve_simulated_fill; record it with ledger.record_fill under the fill_id the approval returns, only if they approve.',
}
