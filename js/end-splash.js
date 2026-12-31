/**
 * @fileoverview End-of-game splash: score, streak, the last 7 days, and links
 * to other GenWise games so players stay for another puzzle.
 * Loads its own stylesheet, so the CSS always matches this script.
 *
 * Run tests: node js/tests/end-splash.test.js
 */
import { localDateKey, yesterdayKey } from './streak.js';

const OTHER_GAMES = [
  { name: 'BorderLine', blurb: "Name a country's neighbours from the map", url: 'https://borderline.genwise.in/' },
  { name: 'NumberCrunch', blurb: 'Five number puzzles. One shot each.', url: 'https://numbercrunch.genwise.in/' },
];

/**
 * The n days ending todayKey, oldest first, with the score percent if played.
 * @param {Object<string, number>} history - 'YYYY-MM-DD' → percent
 * @param {string} todayKey - 'YYYY-MM-DD'
 * @param {number} [n=7]
 * @returns {{key: string, pct: number|null}[]}
 */
export function lastDays(history, todayKey, n = 7) {
  const days = [];
  let key = todayKey;
  for (let i = 0; i < n; i++) {
    days.unshift({ key, pct: history[key] ?? null });
    key = yesterdayKey(key);
  }
  return days;
}

/**
 * Consecutive played days ending today (or yesterday, if today isn't played yet).
 * @param {Object<string, number>} history - 'YYYY-MM-DD' → percent
 * @param {string} todayKey - 'YYYY-MM-DD'
 * @returns {number}
 */
export function streakFrom(history, todayKey) {
  let key = todayKey in history ? todayKey : yesterdayKey(todayKey);
  let streak = 0;
  while (key in history) {
    streak++;
    key = yesterdayKey(key);
  }
  return streak;
}

/** Percent by puzzle date: this device's completions, overlaid by the account's history. */
async function loadHistory() {
  const history = {};
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    const m = k && k.match(/^cluechain_completed_(\d{4}-\d{2}-\d{2})$/);
    if (!m) continue;
    try {
      const { score, maxScore } = JSON.parse(localStorage.getItem(k));
      history[m[1]] = maxScore > 0 ? Math.round((score / maxScore) * 100) : 0;
    } catch { /* ignore a corrupt entry */ }
  }
  if (window.authManager?.isAuthenticated() && window.streakTracker) {
    const result = await window.streakTracker.getActivityHistory({ limit: 30 });
    if (result.success) {
      result.activities.forEach((a) => {
        history[a.game_date] = a.max_possible_score > 0
          ? Math.round((a.score / a.max_possible_score) * 100)
          : a.score;
      });
    }
  }
  return history;
}

/**
 * The player's current daily streak: account history when signed in, plus this device's completions.
 * @param {string} [gameDate] - This puzzle's 'YYYY-MM-DD', counted even before it's saved
 * @param {number} [percent]
 */
export async function currentStreak(gameDate, percent) {
  const history = await loadHistory().catch(() => ({}));
  if (gameDate) history[gameDate] = percent;
  return streakFrom(history, localDateKey(new Date()));
}

function ensureStyles() {
  if (document.getElementById('end-splash-css')) return;
  const link = document.createElement('link');
  link.id = 'end-splash-css';
  link.rel = 'stylesheet';
  link.href = new URL('../assets/css/end-splash.css?v=3', import.meta.url).href;
  document.head.appendChild(link);
}

function tierClass(pct) {
  if (pct === null) return 'none';
  if (pct >= 100) return 'green perfect';
  return pct >= 80 ? 'green' : pct >= 50 ? 'yellow' : 'red';
}

/**
 * Shows the end splash over the finished game.
 * @param {Object} opts
 * @param {number} opts.score
 * @param {number} opts.maxScore
 * @param {number} opts.percent
 * @param {boolean} opts.assisted - Golden key or coin used
 * @param {Object} opts.shareOptions - The standard GenWise share fields (games-api share.js)
 * @param {string} [opts.gameDate] - This puzzle's 'YYYY-MM-DD', counted even before it's saved
 */
export async function showEndSplash({ score, maxScore, percent, assisted, shareOptions, gameDate }) {
  ensureStyles();
  document.getElementById('end-splash')?.remove();

  const todayKey = localDateKey(new Date());
  const history = await loadHistory().catch(() => ({}));
  if (gameDate) history[gameDate] = percent;
  const days = lastDays(history, todayKey);
  const streak = streakFrom(history, todayKey);
  const signedIn = !!window.authManager?.isAuthenticated();

  const dayTiles = days.map(({ key, pct }) => {
    const [y, m, d] = key.split('-').map(Number);
    const weekday = new Date(y, m - 1, d).toLocaleDateString('en-US', { weekday: 'narrow' });
    const title = new Date(y, m - 1, d).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
      + (pct === null ? ': not played' : `: ${pct}%`);
    return `<div class="es-day ${tierClass(pct)}${key === todayKey ? ' today' : ''}" title="${title}">
        <span class="es-day-pct">${pct === null ? '' : pct}</span>
        <span class="es-day-name">${weekday}</span>
      </div>`;
  }).join('');

  const games = OTHER_GAMES.map((g) => `
      <a class="es-game" href="${g.url}">
        <span class="es-game-name">${g.name}</span>
        <span class="es-game-blurb">${g.blurb}</span>
        <span class="es-game-go" aria-hidden="true">&rarr;</span>
      </a>`).join('');

  const splash = document.createElement('div');
  splash.id = 'end-splash';
  splash.className = 'end-splash';
  splash.setAttribute('role', 'dialog');
  splash.setAttribute('aria-modal', 'true');
  splash.setAttribute('aria-labelledby', 'end-splash-title');
  splash.innerHTML = `
    <div class="es-card">
      <a class="es-brand" href="https://games.genwise.in" title="More GenWise Games"><img src="${new URL('../assets/brand/genwise-games-on-light.svg', import.meta.url).href}" alt="GenWise Games"></a>
      ${percent >= 100 ? '<div class="es-crown" aria-hidden="true">&#x1F451;</div>' : ''}
      <h2 id="end-splash-title">Chain Complete!</h2>
      <div class="es-score">${percent}%</div>
      <p class="es-sub">${score} of ${maxScore} points${assisted ? ' · assisted' : ''}</p>

      <div class="es-streak">
        <span class="es-streak-num">&#x1F525; ${streak}</span>
        <span class="es-streak-label">day streak</span>
      </div>
      ${signedIn ? '' : '<p class="es-note">Sign in to keep your streak on every device.</p>'}

      <div class="es-week" aria-label="Your last 7 days">${dayTiles}</div>

      <div class="es-actions">
        <genwise-share></genwise-share>
        <button type="button" class="es-close">See your chain</button>
      </div>

      <h3 class="es-more">Play another GenWise game</h3>
      <div class="es-games">${games}</div>
    </div>`;

  const close = () => {
    splash.remove();
    document.removeEventListener('keydown', onKey);
  };
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  splash.querySelector('.es-close').addEventListener('click', close);
  splash.addEventListener('click', (e) => { if (e.target === splash) close(); });
  document.addEventListener('keydown', onKey);
  splash.querySelector('genwise-share').options = shareOptions;

  document.body.appendChild(splash);
  splash.querySelector('.es-close').focus();
}
