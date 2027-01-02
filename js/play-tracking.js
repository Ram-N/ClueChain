/**
 * @fileoverview Anonymous play events for the GenWise usage dashboard (games-api track.js, /admin).
 * Reads the game state and sends counts only: no names, no account ids. window.genwiseTrack may be
 * missing (script blocked or still loading); then nothing is sent and the game is unaffected.
 */

import { gameState, marketState, getCurrentParagraph, getCurrentWords } from "./game-state.js?v=1.2";

function send(event, data) {
  const puzzleDate = getCurrentParagraph()?.fullDate;
  if (puzzleDate) window.genwiseTrack?.(event, { game: "cluechain", puzzle_date: puzzleDate, ...data });
}

function wordCounts() {
  const words = getCurrentWords();
  return { words_found: words.filter((w) => w.found).length, total_words: words.length };
}

/** Letters confirmed: the puzzle has started. Records the opening vowel and consonants. */
export function trackStart() {
  const { selectedVowel, selectedConsonants } = gameState.current;
  send("start", { detail: { vowel: selectedVowel, consonants: [...selectedConsonants].sort().join("") } });
}

/** After each correct word, so a player who leaves mid-game still shows how far they got. */
export function trackProgress() {
  send("progress", { score: gameState.current.score, ...wordCounts() });
}

/** Game over. */
export function trackFinish(score, maxScore) {
  const c = gameState.current;
  const words = getCurrentWords();
  send("finish", {
    score,
    max_score: maxScore,
    ...wordCounts(),
    assisted: !!c.assistedPlay,
    detail: {
      wrong: c.wrongGuesses,
      near_misses: c.nearMisses,
      // Steps down to easier clues, summed over words (0 = solved every word on its hardest clue)
      easier_clues: words.reduce((n, w) => n + (w.lowestClueIndexSeen || 0), 0),
      revealed: words.filter((w) => w.revealed).length,
      // Marketplace purchases: everything owned minus the 3 opening letters and the golden coin's letter
      letters_bought: marketState.vowels.size + marketState.consonants.size - 3 - (c.goldenCoinUsed ? 1 : 0),
      key: !!c.goldenKeyUsed,
      coin: !!c.goldenCoinUsed,
    },
  });
}
