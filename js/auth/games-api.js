/**
 * @fileoverview Client for the shared EduGames backend (Ram-N/games-api).
 * The session cookie lives on .genwise.in, so sign-in works on cluechain.genwise.in.
 * On localhost it talks to a local `wrangler dev` instead.
 */

const GAMES_API_URL = ['localhost', '127.0.0.1'].includes(window.location.hostname)
  ? 'http://localhost:8787'
  : 'https://games-api.genwise.in';

async function gamesApi(path, init = {}) {
  const res = await fetch(GAMES_API_URL + path, {
    ...init,
    credentials: 'include',
    headers: init.body ? { 'Content-Type': 'application/json', ...init.headers } : init.headers,
  });
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

window.gamesApi = gamesApi;
