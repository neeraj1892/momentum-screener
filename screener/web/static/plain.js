// Plain-language glossary for jargon verdicts/health/components/reasons.
// Display-only — never mutates underlying scores/data, just relabels the
// view. Shared by index.html and reco.html (both load it via <script src>).
// Depends on a host-page global `fmt(n)` number formatter already being
// defined before volatilityStory()/earningsStory() are called.
const GLOSSARY = {
  // The one-word action the reco analyzer's decision layer resolves to
  // (specs/recommendation-analyzer-revamp.md). Deliberately plain: this is
  // the only thing a time-poor reader is expected to act on, so it must read
  // as an instruction, not as a category. Tranche COUNT is config-driven
  // (reco_analyzer.decision.tranche_count) so it is never spelled out here —
  // the card shows the real number alongside.
  call: {
    'BUY NOW': 'Buy now',
    'BUY IN PARTS': 'Buy gradually, in parts',
    'SELL': 'Sell — get out',
    'BOOK PARTIAL': 'Sell part, keep the rest',
    'HOLD': 'Hold — nothing to do',
    'WAIT': 'Good stock, wait for a lower price',
    'WATCH': 'Keep an eye on it',
    'REVIEW': 'Old call — re-check the thesis',
    'BOOKED': 'Target already hit — nothing to do',
    'AVOID': 'Avoid for now',
    'SKIP': 'Skip it',
  },
  verdict: {
    'Too Late': 'Already ran up — entry looks late',
    'Wait for Pullback': 'Good stock, wait for a dip',
    'Accumulate': 'Buy gradually',
    'Watchlist': 'Keep an eye on it',
    'Expired': 'Too old to act on — skip it',
  },
  health: {
    'Too extended': 'Stretched — risen a lot fast',
    'Deteriorated': 'Weaker than when recommended',
    'Still attractive': 'Still looks good',
    'Expired': 'Call is stale for its type',
  },
  component: {
    'market_compatibility': 'Fits current market?',
    'relative_strength': 'Beating the index?',
    'technical': 'Chart trend',
    'momentum': 'Recent strength',
  },
  // Plan 12 Phase 4: one plain-English line per micro-cap lens -- who the
  // investor is (for the six persona lenses) or what's being checked (for
  // the six analytical lenses), so a hover on the lens name in the
  // micro-cap panel explains it without a finance-jargon dictionary.
  lens: {
    'capital': 'Is the capital already in the business earning its keep? Checks ROCE level and trend.',
    'liquidity': "Can you actually trade this, or should you size down for it? Checks average daily traded value and delivery-volume trend — the read flips by horizon: a trading risk short-term, a 'size down, don't avoid' note long-term.",
    'market_trend': 'Is the broad market backdrop supportive of a new trade today? Checks the market trend/volatility regime and breadth (short-horizon only).',
    'index_performance': "Is the Nifty Microcap 250 index itself beating the market right now? Checks the index's own relative strength vs the benchmark.",
    'stage': "Is the chart in Weinstein's buy zone? Checks whether the stock is in Stage 2 (Advancing) and how healthy that stage looks.",
    'technicals': 'Do trend, momentum, volume and relative strength all confirm right now? Reuses the main scan\'s own composite-score components.',
    'jhunjhunwala': "Rakesh Jhunjhunwala's conviction lens: does a multi-year quality-durability record and valuation discipline support holding through volatility?",
    'buffett': "Warren Buffett's quality checklist: high return on equity, low debt, cash-backed (not paper) profits, and stable margins.",
    'kacholia': "Ashish Kacholia's hunting-ground lens: accelerating revenue and margins, an earnings beat, rising institutional interest, and small enough to still be his kind of bet.",
    'bakshi': "Sanjay Bakshi's torpedo-avoidance-first lens: no promoter pledge red flag, healthy interest cover and net debt, honest (cash-backed) earnings, then quality at a reasonable price.",
    'greenblatt': "Joel Greenblatt's Magic Formula, as a PROXY (no enterprise-value data here): ranks by capital efficiency (ROCE) and a cheap-earnings stand-in (1/PE).",
    'cassel': "Ian Cassel's micro-cap-specific lens: real promoter skin in the game, a multi-year revenue uptrend, and treating illiquidity as an edge to size around, not a reason to avoid.",
  },
};
const gloss = (cat, key) => (GLOSSARY[cat] && GLOSSARY[cat][key]) || key;
const componentLabel = k => GLOSSARY.component[k] || k.replace(/_/g,' ');

const reasonText = s => !s ? s : s
  .replace(/^(.+?) \((.+?)-style\) in (.+?) \/ (.+?) -> (\d+)\/100$/,
    'The source originally flagged this as a "$1" call (a $2-style approach) — right now the broader market is in a "$3" trend with "$4" volatility, which is why it only fits the current market $5/100 (this is separate from the verdict below)')
  .replace(/price above rising 20\/50\/200 EMA stack/g, "it's trading above its short, medium and long-term average lines, which are all sloping upward — a textbook uptrend")
  .replace(/price below 20 EMA/g, "it's trading below its 20-day average price — a short-term warning sign")
  .replace(/price below 50 EMA/g, "it's trading below its 50-day average price — a medium-term warning sign")
  .replace(/price below 200 EMA/g, "it's trading below its 200-day average price — a long-term warning sign")
  .replace(/EMAs not aligned 20>50>200/g, "its short, medium and long-term average lines aren't stacked the way they would be in a healthy uptrend")
  .replace(/higher highs/g, 'each recent peak has topped the last one')
  .replace(/higher lows/g, "each dip has held above the previous one — buyers stepping in earlier each time")
  .replace(/50 EMA rising/g, "its 50-day average trend line is pointing up")
  .replace(/RSI (\d+) in ideal (\d+)-(\d+) band/g, 'its momentum gauge (RSI $1) is in the sweet spot — not overheated, not weak')
  .replace(/ADX (\d+) confirms trend strength/g, 'the trend-strength reading (ADX $1) shows this is a real trend, not just noise')
  .replace(/MACD above signal with positive histogram/g, "its trend-following indicator (MACD) is pointing up")
  .replace(/20-day ROC ([\d.-]+)% — steady, not parabolic/g, "it's gained $1% over the last 20 days — a steady climb, not a risky spike")
  .replace(/relative volume ([\d.]+)x \(expansion\)/g, 'trading volume is running $1x normal — more people are piling in')
  .replace(/relative volume ([\d.]+)x building/g, 'trading volume is starting to pick up ($1x normal)')
  .replace(/OBV rising \(accumulation\)/g, 'the volume trend shows steady buying pressure building underneath')
  .replace(/up\/down volume ratio ([\d.]+)/g, 'buying volume has outweighed selling volume ($1x)')
  .replace(/sector outperforming Nifty by ([\d.]+)% over (\d+) sessions/g, "its sector as a whole is beating the market by $1% over the last $2 trading days")
  .replace(/outperforming Nifty by ([\d.]+)% over (\d+) sessions/g, "it's beaten the overall market by $1% over the last $2 trading days")
  .replace(/sector lagging Nifty by ([\d.]+)%/g, 'its sector as a whole is lagging the broader market by $1%')
  .replace(/low beta ([\d.]+)/g, 'it moves less sharply than the market (beta $1) — relatively steady')
  .replace(/controlled 6-month drawdown \(([\d.-]+)%\)/g, 'over the last 6 months its worst dip was a manageable $1%')
  .replace(/stable ATR/g, "its day-to-day price swings have been steady, not erratic")
  .replace(/extended ([\d.]+)% above 50 EMA \(max (\d+)%\)/g, "it's run up $1% above its 50-day average — beyond the usual $2% comfort zone, so it may be due a pause")
  .replace(/parabolic: \+(\d+)% in 20 sessions/g, "it's shot up $1% in just the last 20 trading days — a spike like that can reverse fast")
  .replace(/exhausted gap-up of ([\d.]+)% not held/g, "it jumped $1% at the open on a big day but couldn't hold those gains — a caution sign")
  .replace(/RSI (\d+) above hard cap (\d+)/g, 'its momentum gauge (RSI $1) has pushed into overbought territory (above $2)')
  .replace(/beta (\d+(?:\.\d+)?) above cap (\d+(?:\.\d+)?)/g, 'it swings $1x as hard as the market — more than the $2x comfort limit')
  .replace(/ATR ([\d.]+)% of price too volatile/g, 'its daily price swings ($1% of price) are too wild for comfort')
  .replace(/sitting on weak\/undefined support/g, "there's no solid price floor nearby to cushion a further drop")
  .replace(/distribution days/g, 'heavy selling days')
  .replace(/MFE\/MAE/g, 'best/worst it reached after the call');

function volatilityStory(atrPct) {
  if (atrPct == null) return "volatility data isn't available";
  if (atrPct < 1.5) return `it moves fairly calmly day to day (about ${fmt(atrPct)}% average daily swing)`;
  if (atrPct < 3) return `it has fairly normal day-to-day swings (about ${fmt(atrPct)}% on average)`;
  return `it can swing hard day to day (about ${fmt(atrPct)}% average daily move) — size any position accordingly`;
}

function earningsStory(qr) {
  if (!qr) return "There's no fresh quarterly data to go on here";
  const bits = [];
  if (qr.revenue_yoy_pct != null) bits.push(`revenue ${qr.revenue_yoy_pct>=0?'grew':'fell'} ${fmt(Math.abs(qr.revenue_yoy_pct))}%`);
  if (qr.profit_yoy_pct != null) bits.push(`net profit ${qr.profit_yoy_pct>=0?'grew':'fell'} ${fmt(Math.abs(qr.profit_yoy_pct))}%`);
  const body = bits.length ? `In the most recent quarter, ${bits.join(' and ')}, both versus a year earlier`
                           : "The latest quarterly numbers didn't show a clear direction";
  return qr.user_provided
    ? `${body} (figures you corrected${qr.note?` — ${qr.note}`:''})`
    : `${body} <span class="reasons">(via Yahoo Finance — this can diverge from official filings, especially for banks/NBFCs; correct it below if you spot a mismatch)</span>`;
}
