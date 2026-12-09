/**
 * @fileoverview Streak tracking functionality for ClueChain
 * Handles recording game activities and managing user streaks
 */

// ---------------------------------------------------------------------------
// Private helpers (mirrors streak.js — kept here because streak-tracker.js
// is a plain <script>, not an ES module, and cannot import streak.js)
// ---------------------------------------------------------------------------

function _localDateKey(date) {
  const y = date.getFullYear()
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  return `${y}-${m}-${d}`
}

function _yesterdayKey(todayKey) {
  const [y, m, d] = todayKey.split('-').map(Number)
  const noon = new Date(y, m - 1, d, 12, 0, 0)
  noon.setDate(noon.getDate() - 1)
  return _localDateKey(noon)
}

// ---------------------------------------------------------------------------

class StreakTracker {
  constructor() {
    this.initialized = false;
    this.activityTypes = {
      GAME_COMPLETED: 'game_completed',
      GAME_STARTED: 'game_started'
    };
  }

  /**
   * Initialize the streak tracker
   * @returns {Promise<void>}
   */
  async initialize() {
    if (this.initialized) {
      return;
    }

    this.initialized = true;
  }

  /**
   * Record a game activity
   * @param {string} activityType - Type of activity
   * @param {Object} gameData - Game data
   * @returns {Promise<Object>} Recording result
   */
  async recordActivity(activityType, gameData = {}) {
    if (!this.initialized) {
      await this.initialize();
    }

    if (!window.authManager.isAuthenticated()) {
      return { success: false, error: new Error('User not authenticated') };
    }

    try {
      const today = _localDateKey(new Date());
      const result = await window.gamesApi('/cluechain/activities', {
        method: 'POST',
        body: JSON.stringify({
          activity_date: today,                     // Always today — streak = consecutive days you played
          game_date: gameData.gameDate || today,    // The puzzle date (for calendar display)
          score: gameData.score || 0,
          max_possible_score: gameData.maxPossibleScore || 0,
          words_found: gameData.wordsFound || 0,
          total_words: gameData.totalWords || 0,
        }),
      });
      return { success: true, ...result };
    } catch (error) {
      console.error('❌ Failed to record activity:', error);
      return { success: false, error };
    }
  }

  /**
   * Record game completion
   * @param {Object} gameData - Game completion data
   * @returns {Promise<Object>} Recording result
   */
  async recordGameCompletion(gameData) {
    const result = await this.recordActivity(this.activityTypes.GAME_COMPLETED, gameData);
    // Refresh streak display in UI after recording
    if (window.authUI) {
      window.authUI.loadUserStreak();
    }
    return result;
  }

  /**
   * Get current streak for user
   * @param {string} activityType - Type of activity
   * @returns {Promise<Object>} Streak data
   */
  async getCurrentStreak(activityType = this.activityTypes.GAME_COMPLETED) {
    if (!this.initialized) {
      await this.initialize();
    }

    if (!window.authManager.isAuthenticated()) {
      return { success: false, error: new Error('User not authenticated') };
    }

    try {
      // Calculate streak directly from activity history
      const result = await this.getActivityHistory({ activityType, limit: 365 });
      if (!result.success) throw result.error;

      const streak = this.calculateStreakFromActivities(result.activities);
      return { success: true, streak };
    } catch (error) {
      console.error('❌ Failed to get current streak:', error);
      return { success: false, error };
    }
  }

  /**
   * Get user activity history
   * @param {Object} options - Query options
   * @returns {Promise<Object>} Activity history
   */
  async getActivityHistory(options = {}) {
    if (!this.initialized) {
      await this.initialize();
    }

    if (!window.authManager.isAuthenticated()) {
      return { success: false, error: new Error('User not authenticated') };
    }

    try {
      const { limit = 30 } = options;
      const activities = await window.gamesApi(`/cluechain/activities?limit=${limit}`);
      return { success: true, activities };
    } catch (error) {
      console.error('❌ Failed to get activity history:', error);
      return { success: false, error };
    }
  }

  /**
   * Check if user has already completed a specific puzzle (by game_date)
   * @param {string} gameDate - The puzzle date in YYYY-MM-DD format
   * @returns {Promise<Object>} { success, completed, score, maxScore }
   */
  async hasCompletedPuzzle(gameDate) {
    if (!this.initialized) {
      await this.initialize();
    }

    if (!window.authManager.isAuthenticated()) {
      return { success: false, error: new Error('User not authenticated') };
    }

    try {
      const data = await window.gamesApi(`/cluechain/activities/${gameDate}`);
      if (data) {
        return {
          success: true,
          completed: true,
          score: data.score,
          maxScore: data.max_possible_score
        };
      }

      return { success: true, completed: false };
    } catch (error) {
      console.error('Failed to check puzzle completion:', error);
      return { success: false, error };
    }
  }

  /**
   * How everyone who finished this puzzle on its own date did. Counts and averages only,
   * and only once 5 people have played (games-api returns nulls below that).
   * @param {string} gameDate - The puzzle date in YYYY-MM-DD format
   * @returns {Promise<Object>} { success, stats: { players, perfect, average, beat } }
   */
  async getCommunityStats(gameDate) {
    try {
      const stats = await window.gamesApi(`/cluechain/community?date=${gameDate}`);
      return { success: true, stats };
    } catch (error) {
      console.error('Failed to get community stats:', error);
      return { success: false, error };
    }
  }

  /**
   * Calculate streak from raw activity data
   * @param {Array} activities - Array of activity records
   * @returns {Object} Calculated streak information
   */
  calculateStreakFromActivities(activities) {
    if (!activities || activities.length === 0) {
      return {
        current_streak: 0,
        longest_streak: 0,
        last_activity_date: null
      };
    }

    // Sort activities by date string (newest first) — lexicographic order is correct for YYYY-MM-DD
    const sortedActivities = activities.sort((a, b) =>
      b.activity_date.localeCompare(a.activity_date)
    );

    // Deduplicate by date string (multiple activities on same day count as one)
    const uniqueDates = [...new Set(sortedActivities.map(a => a.activity_date))];

    // Check if the most recent activity is today or yesterday — if not, streak is already broken
    const todayStr = _localDateKey(new Date());
    const mostRecentStr = uniqueDates[0];
    const stillActive = mostRecentStr === todayStr || mostRecentStr === _yesterdayKey(todayStr);

    let currentStreak = 0;
    let longestStreak = 0;
    let tempStreak = 0;
    let lastDateStr = null;
    let currentStreakLocked = false; // true once we've hit the first gap

    for (let i = 0; i < uniqueDates.length; i++) {
      if (lastDateStr === null) {
        tempStreak = 1;
        lastDateStr = uniqueDates[i];
      } else {
        // Calendar-safe consecutive check: is uniqueDates[i] the day before lastDateStr?
        const isConsecutive = uniqueDates[i] === _yesterdayKey(lastDateStr);

        if (isConsecutive) {
          tempStreak++;
        } else {
          // First gap hit — lock in the current streak (the leading segment)
          if (!currentStreakLocked) {
            currentStreak = stillActive ? tempStreak : 0;
            currentStreakLocked = true;
          }
          longestStreak = Math.max(longestStreak, tempStreak);
          tempStreak = 1;
        }

        lastDateStr = uniqueDates[i];
      }
    }

    // Handle case where loop ended without a gap (all days consecutive)
    if (!currentStreakLocked) {
      currentStreak = stillActive ? tempStreak : 0;
    }

    longestStreak = Math.max(longestStreak, tempStreak);

    return {
      current_streak: currentStreak,
      longest_streak: longestStreak,
      last_activity_date: sortedActivities[0].activity_date
    };
  }
}

// Create global instance
window.streakTracker = new StreakTracker();

// Export for module systems
if (typeof module !== 'undefined' && module.exports) {
  module.exports = StreakTracker;
}
