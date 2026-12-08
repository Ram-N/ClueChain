/**
 * @fileoverview Authentication manager for ClueChain
 * Handles user authentication, session management, and auth state changes.
 * Sign-in is shared across the genwise.in games through games-api.
 */

class AuthManager {
  constructor() {
    this.currentUser = null; // { id, name } (games-api returns only the first name, never email)
    this.authListeners = new Set();
    this.initialized = false;
  }

  /**
   * Initialize the authentication manager
   * @returns {Promise<void>}
   */
  async initialize() {
    if (this.initialized) {
      return;
    }

    try {
      this.currentUser = await window.gamesApi('/me');
      if (this.currentUser) {
        localStorage.removeItem('cluechain_guest_mode');
        this.notifyAuthListeners('INITIAL_SESSION', { user: this.currentUser });
      }
    } catch (error) {
      console.error('❌ Failed to reach games-api:', error);
      this.currentUser = null;
    }
    this.initialized = true;
  }

  /**
   * Sign in with Google. games-api sends the player to Google and back to this page.
   * @returns {Promise<Object>} Auth result
   */
  async signInWithGoogle() {
    try {
      const { url } = await window.gamesApi('/api/auth/sign-in/social', {
        method: 'POST',
        body: JSON.stringify({ provider: 'google', callbackURL: window.location.href }),
      });
      window.location.href = url;
      return { success: true };
    } catch (error) {
      console.error('❌ Google sign in failed:', error);
      return { success: false, error };
    }
  }

  /**
   * Sign out current user (signs out of every genwise.in game)
   * @returns {Promise<Object>} Sign out result
   */
  async signOut() {
    try {
      await window.gamesApi('/api/auth/sign-out', { method: 'POST', body: '{}' });
      this.currentUser = null;
      this.notifyAuthListeners('SIGNED_OUT', null);
      return { success: true };
    } catch (error) {
      console.error('❌ Sign out failed:', error);
      return { success: false, error };
    }
  }

  /**
   * Get current user
   * @returns {Object|null} Current user or null
   */
  getCurrentUser() {
    return this.currentUser;
  }

  /**
   * Check if user is authenticated
   * @returns {boolean} Authentication status
   */
  isAuthenticated() {
    return this.currentUser !== null;
  }

  /**
   * Get current session
   * @returns {Promise<Object>} Current session
   */
  async getCurrentSession() {
    return { success: true, session: this.currentUser ? { user: this.currentUser } : null };
  }

  /**
   * Add authentication state listener
   * @param {Function} listener - Callback function
   */
  addAuthListener(listener) {
    this.authListeners.add(listener);
  }

  /**
   * Remove authentication state listener
   * @param {Function} listener - Callback function
   */
  removeAuthListener(listener) {
    this.authListeners.delete(listener);
  }

  /**
   * Notify all auth listeners
   * @param {string} event - Event type
   * @param {Object} data - Event data
   * @private
   */
  notifyAuthListeners(event, data) {
    this.authListeners.forEach(listener => {
      try {
        listener(event, data);
      } catch (error) {
        console.error('❌ Auth listener error:', error);
      }
    });
  }
}

// Create global instance
window.authManager = new AuthManager();

// Export for module systems
if (typeof module !== 'undefined' && module.exports) {
  module.exports = AuthManager;
}
