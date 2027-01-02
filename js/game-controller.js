/**
 * @fileoverview Game initialization and event handling module for ParaSight.
 * Manages game lifecycle, data loading, and event coordination.
 * @module game-controller
 */

import {
  checkGuess,
  getCurrentParagraph,
  getCurrentWords,
  getCurrentScore,
  getMaxScore,
  getChosenVowel,
  setCurrentParagraph,
  setCurrentWords,
  setGameParameters,
  setAllParagraphs,
  setSuffixConfig,
  getAvailableDates,
  setAvailableDates,
  isInitPhase,
  isSelectionComplete,
  revealSelectedLetters,
  revealNextSuffix,
  initializeSuffixes,
  resetGameState,
  showInitialCluesAfterSelection,
} from "./game-state.js?v=1.2";

import {
  renderParagraph,
  renderClues,
  updateScore,
  showGameOver,
  resetUI,
  setupMarketplace,
  updateLetterCounts,
  showToast,
  animateClueForWord,
  updateInputState,
  addNotification,
  clearNotifications,
  showInitialMessage,
  addCorrectGuessNotification,
  addIncorrectGuessNotification,
  addNearMissNotification,
  handleGoldenKey,
  handleGoldenCoin,
  showLetterSelectionModal,
  showAuthGateIfNeeded,
  showSplashIfNeeded,
  hideSplash,
  setupMobileLayout,
  showReplayWarning,
} from "./ui-manager.js?v=1.8";
import { trackProgress } from "./play-tracking.js";

import {
  highlightCorrectWord,
  createSparklesAroundElement
} from "./animations.js";

/**
 * Saves puzzle completion to localStorage
 * @private
 */
function saveCompletion() {
  const paragraph = getCurrentParagraph();
  if (!paragraph || !paragraph.fullDate) return;
  const key = `cluechain_completed_${paragraph.fullDate}`;
  try {
    localStorage.setItem(key, JSON.stringify({
      score: getCurrentScore(),
      maxScore: getMaxScore(),
    }));
  } catch (e) {
    console.warn("Failed to save completion to localStorage:", e);
  }
}

/**
 * Sets up the game UI and initializes event handlers
 * @private
 */
function setupGame() {
  resetUI();
  renderParagraph("");
  renderClues();
  setupGuessInput();
}

/**
 * Sets up the word guessing form and its event handlers
 * @private
 */
function setupGuessing() {
  console.log("Setting up guessing form...");
  const form = document.getElementById("guess-form");
  const input = document.getElementById("guess-input");

  if (!form || !input) {
    console.error("Could not find form or input elements:", { form, input });
    return;
  }

  form.addEventListener("submit", handleGuess);
}

/**
 * Handles player's word guess submissions
 * @param {Event} e - The submit event object
 * @private
 */
function handleGuess(e) {
  e.preventDefault();
  const input = document.getElementById("guess-input");
  if (!input || !(input instanceof HTMLInputElement)) return;

  const guess = input.value.trim();
  if (!guess) return;

  console.log("Submitted guess:", guess);
  const result = checkGuess(guess);
  if (result.success && !result.gameComplete) trackProgress(); // usage dashboard (anonymous)

  if (result.success) {
    input.classList.add("correct");
    setTimeout(() => input.classList.remove("correct"), 1000);

    // Reveal next suffix after correct guess
    const suffixRevealed = revealNextSuffix();
    if (suffixRevealed) {
      console.log("Revealed new suffix after correct guess");
    }

    renderParagraph(getChosenVowel());
    
    // Add visual celebration to the found word
    const word = getCurrentWords().find(w => w.word.toLowerCase() === guess.toLowerCase());
    setTimeout(() => {
      // Find all instances of the newly found word in the paragraph
      if (word) {
        // Find all found word spans
        const foundElements = document.querySelectorAll('span.found');
        let foundCount = 0;
        
        foundElements.forEach(element => {
          // Check if this element contains our word
          if (element.textContent.trim().toLowerCase() === word.word.toLowerCase()) {
            // Apply animation and sparkles to this element
            highlightCorrectWord(element);
            foundCount++;
          }
        });
        
        // If we didn't find any elements, try once more with a broader approach
        if (foundCount === 0) {
          console.log("Using broader search for word:", word.word);
          document.querySelectorAll('[data-masked="true"]').forEach(element => {
            if (element.textContent.includes(word.word)) {
              highlightCorrectWord(element);
            }
          });
        }
      }
    }, 200); // Slight delay to ensure DOM has updated
    
    renderClues();
    updateScore();
    updateLetterCounts();
    
    // Add notification for correct guess
    addCorrectGuessNotification(guess, result.pointsEarned);
    
    // Show additional context about point reduction if applicable
    if (word) {
      const lowestClueIndexSeen = word.lowestClueIndexSeen || 0;
      const originalPoints = word.clues && word.clues[0] ? word.clues[0].points : 0;
      
      if (lowestClueIndexSeen > 0 && originalPoints > result.pointsEarned && !word.goldenKeyProtected) {
        showToast(`Points reduced from ${originalPoints} because you viewed easier clues`, "info");
      }

      // Animate the clue tumbling down
      animateClueForWord(word.word);
    }

    if (result.gameComplete) {
      console.log("Game complete detected! Triggering end game.");

      // Record game completion for streak tracking (only for authenticated users)
      if (window.streakTracker && window.authManager && window.authManager.isAuthenticated()) {
        const words = getCurrentWords();
        const paragraph = getCurrentParagraph();
        const fullDate = paragraph ? paragraph.fullDate : null;
        window.streakTracker.recordGameCompletion({
          gameDate: fullDate,
          score: getCurrentScore(),
          maxPossibleScore: getMaxScore(),
          wordsFound: words.filter(w => w.found || w.revealed).length,
          totalWords: words.length,
        }).catch(err => console.warn("Failed to record game completion:", err));
      }

      saveCompletion();
      showGameOver();
    }
  } else if (result.nearMiss) {
    input.classList.add("near-miss");
    setTimeout(() => input.classList.remove("near-miss"), 1000);

    // Show near-miss warning — no score penalty
    addNearMissNotification(guess);

    // Still reveal suffix and re-render so the player sees updated state
    const suffixRevealed = revealNextSuffix();
    if (suffixRevealed) {
      console.log("Revealed new suffix after near-miss");
    }

    renderParagraph(getChosenVowel());
    renderClues();
    // No updateScore() — score unchanged on near-miss
  } else {
    input.classList.add("wrong");
    setTimeout(() => input.classList.remove("wrong"), 1000);

    // Add notification for incorrect guess
    addIncorrectGuessNotification(guess, result.penalty);

    // Reveal next suffix after wrong guess too
    const suffixRevealed = revealNextSuffix();
    if (suffixRevealed) {
      console.log("Revealed new suffix after wrong guess");
    }

    renderParagraph(getChosenVowel()); // Also re-render paragraph to show newly revealed suffix
    renderClues();
    updateScore();
  }

  input.value = "";
  // On mobile, dismiss the keyboard so clues are visible; on desktop, keep focus
  if (window.matchMedia("(max-width: 768px)").matches) {
    input.blur();
  } else {
    input.focus();
  }
}

/**
 * Sets up the guess input field and submit button
 */
function setupGuessInput() {
  const input = document.getElementById("guess-input");
  const submitButton = document.getElementById("submit-guess");

  if (!input || !submitButton) return;

  const handleGuess = () => {
    if (!(input instanceof HTMLInputElement)) return;

    const guess = input.value.trim();
    if (!guess) return;

    const result = checkGuess(guess);
    if (result.success && !result.gameComplete) trackProgress(); // usage dashboard (anonymous)
    if (result.success) {
      // Add success visual feedback to input
      input.classList.add("correct");
      setTimeout(() => input.classList.remove("correct"), 1000);
      
      // Reveal next suffix after correct guess
      const suffixRevealed = revealNextSuffix();
      if (suffixRevealed) {
        console.log("Revealed new suffix after correct guess");
      }
      
      // Render updated paragraph
      renderParagraph(getChosenVowel());
      
      // Add visual celebration to the found word
      const word = getCurrentWords().find(w => w.word.toLowerCase() === guess.toLowerCase());
      setTimeout(() => {
        // Find all instances of the newly found word in the paragraph
        if (word) {
          // Find all found word spans
          const foundElements = document.querySelectorAll('span.found');
          let foundCount = 0;
          
          foundElements.forEach(element => {
            // Check if this element contains our word
            if (element.textContent.trim().toLowerCase() === word.word.toLowerCase()) {
              // Apply animation and sparkles to this element
              highlightCorrectWord(element);
              foundCount++;
            }
          });
          
          // If we didn't find any elements, try once more with a broader approach
          if (foundCount === 0) {
            console.log("Using broader search for word:", word.word);
            document.querySelectorAll('[data-masked="true"]').forEach(element => {
              if (element.textContent.includes(word.word)) {
                highlightCorrectWord(element);
              }
            });
          }
        }
      }, 200); // Slight delay to ensure DOM has updated
      
      renderClues();
      updateScore();
      updateLetterCounts();
      
      // Add notification for correct guess
      addCorrectGuessNotification(guess, result.pointsEarned);
      
      // Show additional toast with context about point reduction if applicable
      const lowestClueIndexSeen = word ? word.lowestClueIndexSeen : 0;
      const originalPoints = word && word.clues && word.clues[0] ? word.clues[0].points : 0;
      
      if (lowestClueIndexSeen > 0 && originalPoints > result.pointsEarned && !word?.goldenKeyProtected) {
        showToast(`Points reduced from ${originalPoints} because you viewed easier clues`, "info");
      }

      // Animate the clue tumbling down
      if (word) {
        animateClueForWord(word.word);
      }

      if (result.gameComplete) {
        // Record game completion for streak tracking (only for authenticated users)
        if (window.streakTracker && window.authManager && window.authManager.isAuthenticated()) {
          const words = getCurrentWords();
          const paragraph = getCurrentParagraph();
          const fullDate = paragraph ? paragraph.fullDate : null;
          window.streakTracker.recordGameCompletion({
            gameDate: fullDate,
            score: getCurrentScore(),
            maxPossibleScore: getMaxScore(),
            wordsFound: words.filter(w => w.found || w.revealed).length,
            totalWords: words.length,
          }).catch(err => console.warn("Failed to record game completion:", err));
        }

        saveCompletion();
        showGameOver();
      }
    } else if (result.nearMiss) {
      input.classList.add("near-miss");
      setTimeout(() => input.classList.remove("near-miss"), 1000);

      // Show near-miss warning — no score penalty
      addNearMissNotification(guess);

      // Still reveal suffix and re-render
      const suffixRevealed = revealNextSuffix();
      if (suffixRevealed) {
        console.log("Revealed new suffix after near-miss");
      }

      renderParagraph(getChosenVowel());
      renderClues();
      // No updateScore() — score unchanged on near-miss
    } else {
      input.classList.add("wrong");
      setTimeout(() => input.classList.remove("wrong"), 1000);

      // Add notification for incorrect guess
      addIncorrectGuessNotification(guess, result.penalty);

      // Reveal next suffix after wrong guess too
      const suffixRevealed = revealNextSuffix();
      if (suffixRevealed) {
        console.log("Revealed new suffix after wrong guess");
      }

      // Even for wrong guesses, we need to re-render clues to show newly revealed ones
      renderParagraph(getChosenVowel()); // Also re-render paragraph to show newly revealed suffix
      renderClues();
      updateScore();
    }

    input.value = "";
    // On mobile, dismiss the keyboard so clues are visible; on desktop, keep focus
    if (window.matchMedia("(max-width: 768px)").matches) {
      input.blur();
    } else {
      input.focus();
    }
  };

  submitButton.addEventListener("click", handleGuess);
  input.addEventListener("keyup", (event) => {
    if (event.key === "Enter") {
      handleGuess();
    }
  });
}

/**
 * Renders the current game state
 */
function renderGameState() {
  renderParagraph(""); // Start with no vowels revealed
  renderClues();
  updateScore(); // This now also updates chain links
}

/**
 * Initializes the game and sets up event listeners
 * Entry point for the game
 */
export async function initializeGame() {
  console.log("Window loaded, initializing game...");
  
  // Reset both UI elements and game state for a completely fresh start
  resetGameState(); // Reset the game state first
  resetUI(); // Then reset the UI

  try {
    // Load game parameters
    const params = await fetch("./game_parameters.json").then((r) => r.json());

    // Load suffix configuration
    const suffixConfig = await fetch("./assets/config/suffix_config.json")
      .then(response => response.json())
      .catch(error => {
        console.error("Error loading suffix configuration:", error);
        return { suffixes: [] };
      });
    
    console.log("Loaded suffix configuration:", suffixConfig);

    // Load indexes/daily.json to get the list of available puzzle days
    const dailyIndex = await fetch("./assets/data/indexes/daily.json")
      .then(response => {
        if (response.ok) {
          return response.json();
        } else {
          console.error("Error: indexes/daily.json not found");
          return { generic_days: [], overrides: {} };
        }
      });

    const genericDays = dailyIndex.generic_days || [];
    const overrides = dailyIndex.overrides || {};

    // Store MMDD key list for calendar use
    setAvailableDates(genericDays);

    // Determine today's MMDD (e.g. "0225") to find the matching file
    const dateElement = document.getElementById("current-date");
    const currentDateStr = dateElement ? dateElement.textContent : null;
    let targetMmdd = null;   // 4-char key, e.g. "0225"
    let targetYear = null;   // full year, e.g. "2026"
    if (currentDateStr) {
      try {
        const d = new Date(currentDateStr);
        targetMmdd = `${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`;
        targetYear = String(d.getFullYear());
      } catch (e) {
        console.error("Error parsing date for file lookup:", e);
      }
    }

    // Resolve the puzzle file path: check year-specific override first, then mmdd fallback
    let targetFile = null;
    if (targetMmdd) {
      if (overrides[targetYear] && overrides[targetYear].includes(targetMmdd)) {
        targetFile = `./assets/data/puzzles/daily/yyyy/${targetYear}/${targetMmdd}.json`;
      } else if (genericDays.includes(targetMmdd)) {
        targetFile = `./assets/data/puzzles/daily/mmdd/${targetMmdd}.json`;
      }
    }

    let allParagraphs = [];
    if (targetFile) {
      // Fetch only today's puzzle file
      const data = await fetch(targetFile)
        .then(response => {
          if (!response.ok) throw new Error(`HTTP error ${response.status} while loading ${targetFile}`);
          return response.json();
        })
        .catch(error => {
          console.error(`Error loading ${targetFile}:`, error);
          return null;
        });

      if (data) {
        allParagraphs = [{
          id: data.id,
          date: data.date,
          // The selected puzzle's full date. Not today's year + MM-DD: a December puzzle
          // replayed from the calendar in January belongs to the previous year.
          // Built from the file we loaded, not data.date (a few files' date fields were stale).
          fullDate: `${targetYear}-${targetMmdd.slice(0, 2)}-${targetMmdd.slice(2)}`,
          title: data.title,
          text: data.text,
          hiddenWords: data.hiddenWords
        }];
        console.log(`Loaded puzzle for ${targetMmdd}: ${data.title?.substring(0, 40)}`);
      }
    } else {
      console.log(`No puzzle file found for date: ${targetMmdd}`);
    }

    // Initialize game state
    setGameParameters(params);
    setAllParagraphs(allParagraphs);
    setSuffixConfig(suffixConfig);

    // The targeted fetch above already narrowed allParagraphs to the one matching date
    const selectedParagraph = allParagraphs.length > 0 ? allParagraphs[0] : null;
    
    // If no paragraph found for the current date, handle appropriately
    if (!selectedParagraph) {
      // Display a message that no puzzle is available for this date
      const container = document.getElementById("paragraph-container");
      const dateElement = document.getElementById("current-date");
      const displayDate = dateElement ? dateElement.textContent : "this date";
      
      if (container) {
        container.innerHTML = `
          <div class="no-puzzle-message">
            <h3>No puzzle available for ${displayDate}</h3>
            <p>Use the arrow buttons to navigate to a date with a puzzle.</p>
          </div>
        `;
      }
      
      // Clear other game elements
      const cluesContainer = document.getElementById("clues-container");
      if (cluesContainer) {
        cluesContainer.innerHTML = "";
      }
      
      const scoreValue = document.getElementById("score-value");
      const maxScoreValue = document.getElementById("max-score-value");
      if (scoreValue) scoreValue.textContent = "0";
      if (maxScoreValue) maxScoreValue.textContent = "0";
      hideSplash(); // nothing to start, so show the message instead of the splash

      return; // Exit early, don't try to initialize a game
    }
    if (!selectedParagraph || !Array.isArray(selectedParagraph.hiddenWords)) {
      throw new Error("Invalid paragraph data structure");
    }

    // Check if player has already completed this puzzle
    if (selectedParagraph.fullDate) {
      const completionKey = `cluechain_completed_${selectedParagraph.fullDate}`;
      let alreadyWarned = false;

      // 1. Local check (works for all users, same device)
      try {
        const saved = localStorage.getItem(completionKey);
        if (saved) {
          const { score, maxScore } = JSON.parse(saved);
          showReplayWarning(score, maxScore);
          alreadyWarned = true;
        }
      } catch (e) {
        console.warn("Failed to check completion status:", e);
      }

      // 2. Server-side check (works cross-device for authenticated users)
      if (!alreadyWarned && window.streakTracker && window.authManager && window.authManager.isAuthenticated()) {
        const fullDate = selectedParagraph.fullDate;
        window.streakTracker.hasCompletedPuzzle(fullDate).then(result => {
          if (result.success && result.completed) {
            showReplayWarning(result.score, result.maxScore);
            // Sync to localStorage so future loads are instant
            try {
              localStorage.setItem(completionKey, JSON.stringify({
                score: result.score,
                maxScore: result.maxScore,
              }));
            } catch (e) { /* ignore */ }
          }
        }).catch(err => console.warn("Failed server-side completion check:", err));
      }
    }

    // Initialize game state in the correct order
    // Filter and process hidden words to ensure they exist in the paragraph
    const initialWords = selectedParagraph.hiddenWords
      .filter(
        /** @param {import('./game-state.js').GameWord} word */ (word) => {
          // Test if word appears in the text (case-insensitive)
          const wordRegex = new RegExp(`\\b${word.word}\\b`, "gi");
          const exists = wordRegex.test(selectedParagraph.text);
          if (!exists) {
            console.warn(
              `Warning: Hidden word "${word.word}" not found in paragraph ${selectedParagraph.id}. Ignoring this word.`
            );
          }
          return exists;
        }
      )
      .map(
        /** @param {import('./game-state.js').GameWord} word */ (word) => {
          // Find all positions of the word in the paragraph text
          const positions = [];
          const wordRegex = new RegExp(`\\b${word.word}\\b`, "gi");
          let match;
          while ((match = wordRegex.exec(selectedParagraph.text)) !== null) {
            positions.push({
              start: match.index,
              end: match.index + match[0].length, // Use actual match length in case of different casing
            });
          }

          return {
            ...word,
            found: false,
            positions: positions,
          };
        }
      );
    console.log("Initialized words with positions:", initialWords);
    setCurrentWords(initialWords);
    setCurrentParagraph(selectedParagraph);
    updateScore(); // Ensure score is displayed after initialization        // Set up event listeners
    setupGuessInput();
    
    // Setup marketplace (re-adding event listeners since we cloned tiles in resetUI)
    setupMarketplace();

    // Wire up golden action buttons
    document.getElementById("golden-key-btn")?.addEventListener("click", handleGoldenKey);
    document.getElementById("golden-coin-btn")?.addEventListener("click", handleGoldenCoin);

    // Force a delay to ensure all setup is complete
    setTimeout(() => {
      // If we're in init phase, show the letter selection modal
      if (isInitPhase() && !isSelectionComplete()) {
        // Render masked paragraph behind the modal
        renderParagraph("");
        renderClues();
        updateScore();
        updateLetterCounts(false);
        updateInputState();
        showSplashIfNeeded(() => {
          showAuthGateIfNeeded(() => {
            showLetterSelectionModal();
          });
        });
      } else {
        // Normal game initialization (after selection or on reload)
        // Make sure we have initial clues if selection is already complete
        if (isSelectionComplete()) {
          showInitialCluesAfterSelection();
        }
        renderGameState();
        updateLetterCounts(true); // Update initial letter counts
        // Make sure input is enabled
        updateInputState();
        showSplashIfNeeded(() => {}); // a resumed game also starts at the splash
      }

      // Set up mobile layout (moves DOM elements for phone screens)
      setupMobileLayout();

      // Show one-time banner prompting sign-in for streak tracking (only for guest users)
      if (window.authManager && !window.authManager.isAuthenticated() && !localStorage.getItem('auth-banner-dismissed')) {
        setTimeout(() => {
          showToast('🔥 Sign in to track your streak!', 'info');
          localStorage.setItem('auth-banner-dismissed', 'true');
        }, 2000);
      }
    }, 0);
  } catch (error) {
    console.error("Failed to initialize game:", error);
    hideSplash();
    const container = document.getElementById("paragraph-container");
    if (container) {
      container.innerHTML = "Error loading game data. Please refresh the page.";
    }
  }
}

// Re-export for use in main.js
export { getAvailableDates } from "./game-state.js?v=1.2";
