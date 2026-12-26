'use strict'

// Run from ClueChain root: node js/tests/end-splash.test.js

const { lastDays, streakFrom } = await import('../end-splash.js')

function assertEqual(actual, expected, msg) {
  const a = JSON.stringify(actual)
  const e = JSON.stringify(expected)
  if (a !== e) throw new Error(`${msg}\nExpected: ${e}\nActual:   ${a}`)
}

const h = { '2026-12-26': 100, '2026-12-25': 60, '2026-12-23': 40, '2026-12-01': 90 }

assertEqual(
  lastDays(h, '2026-12-26').map((d) => d.pct),
  [null, null, null, 40, null, 60, 100],
  'lastDays: 7 days oldest first, null where not played',
)
assertEqual(lastDays(h, '2026-12-26')[0].key, '2026-12-20', 'lastDays: starts 6 days back')
assertEqual(lastDays({}, '2026-03-01', 2).map((d) => d.key), ['2026-02-28', '2026-03-01'], 'lastDays: crosses a month')

assertEqual(streakFrom(h, '2026-12-26'), 2, 'streak: today and yesterday')
assertEqual(streakFrom(h, '2026-12-27'), 2, 'streak: still alive before today is played')
assertEqual(streakFrom(h, '2026-12-28'), 0, 'streak: broken after a missed day')
assertEqual(streakFrom({}, '2026-12-26'), 0, 'streak: no history')

console.log('end-splash tests passed')
