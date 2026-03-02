/**
 * Navigation Recording Service
 * Records all user navigation actions for template generation
 */

const API_BASE = process.env.REACT_APP_API_BASE || "http://localhost:8001/api";

class NavigationRecorder {
  constructor() {
    this.sessionId = this.generateSessionId();
    this.isRecording = false;
    this.currentUrl = null;
    this.lastScrollPosition = { x: 0, y: 0 };
    this.history = [];
    this.historyIndex = 0;
    this.currentDepth = 0;
  }

  generateSessionId() {
    return `session_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;
  }

  getSessionId() {
    return this.sessionId;
  }

  async startRecording(startUrl) {
    // Guard: if already recording same URL, skip (React StrictMode fires useEffect twice)
    if (this.isRecording && this.currentUrl === startUrl) {
      console.log('🎬 Already recording:', startUrl.substring(0, 60));
      return;
    }
    // Reset session ID on fresh start so each scrape gets a clean session
    this.sessionId = this.generateSessionId();
    this.isRecording = true;
    this.currentUrl = startUrl;
    this.history = [startUrl];
    this.historyIndex = 0;
    this.currentDepth = 0;
    console.log('🎬 Navigation recording started', { sessionId: this.sessionId, startUrl });

    // Notify backend to create the server-side session
    try {
      await fetch(`${API_BASE}/navigation/start-recording`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({ url: startUrl })
      });
    } catch (error) {
      console.warn('Failed to start backend recording session:', error);
    }
  }

  stopRecording() {
    this.isRecording = false;
    console.log('🛑 Navigation recording stopped');
  }

  reset() {
    this.sessionId = this.generateSessionId();
    this.isRecording = false;
    this.currentUrl = null;
    this.lastScrollPosition = { x: 0, y: 0 };
    this.history = [];
    this.historyIndex = 0;
    this.currentDepth = 0;
  }

  // Track navigation history and depth
  updateNavigation(newUrl) {
    if (!this.isRecording) return;

    // Only add to history if it's a new URL
    if (newUrl !== this.currentUrl) {
      // If we're going forward (not back)
      if (this.historyIndex < this.history.length - 1) {
        // Remove forward history
        this.history = this.history.slice(0, this.historyIndex + 1);
      }

      this.history.push(newUrl);
      this.historyIndex = this.history.length - 1;
      this.currentDepth = this.historyIndex;
      this.currentUrl = newUrl;

      console.log('📍 Navigation updated:', {
        url: newUrl,
        depth: this.currentDepth,
        historyIndex: this.historyIndex
      });
    }
  }

  // Get current depth based on navigation history
  getCurrentDepth() {
    return this.currentDepth;
  }

  // Get main pattern (container selector) from current page
  async getMainPattern() {
    // This would need to be implemented to get container info from the picker
    // For now, return null and let backend auto-detect
    return null;
  }

  async recordClick(fromUrl, toUrl, selector, elementText = null, containerSelector = null) {
    if (!this.isRecording) return;

    try {
      const response = await fetch(`${API_BASE}/navigation/record-click`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({
          from_url: fromUrl,
          to_url: toUrl,
          click_selector: selector,
          element_text: elementText,
          // Ground-truth container selector detected at click time in the iframe.
          // This tells the backend which container the clicked item belongs to,
          // avoiding the guesswork of auto-detecting from 800+ elements.
          container_selector: containerSelector || null
        })
      });

      if (response.ok) {
        const data = await response.json();
        console.log('📝 Recorded click (container:', containerSelector, '):', data);
        this.currentUrl = toUrl;
        return data;
      }
    } catch (error) {
      console.error('Error recording click:', error);
    }
  }

  async recordScroll(url, scrollX, scrollY) {
    if (!this.isRecording) return;

    // Only record if scroll position changed significantly
    const deltaX = Math.abs(scrollX - this.lastScrollPosition.x);
    const deltaY = Math.abs(scrollY - this.lastScrollPosition.y);

    if (deltaX < 50 && deltaY < 50) return; // Ignore small scrolls

    this.lastScrollPosition = { x: scrollX, y: scrollY };

    try {
      await fetch(`${API_BASE}/navigation/record-scroll`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({
          url: url,
          scroll_x: scrollX,
          scroll_y: scrollY
        })
      });
    } catch (error) {
      console.error('Error recording scroll:', error);
    }
  }

  async recordUrlChange(fromUrl, toUrl, changeType = 'navigation') {
    if (!this.isRecording) return;

    try {
      const response = await fetch(`${API_BASE}/navigation/record-url-change`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({
          from_url: fromUrl,
          to_url: toUrl,
          change_type: changeType
        })
      });

      if (response.ok) {
        const data = await response.json();
        console.log('📝 Recorded URL change:', data);
        this.currentUrl = toUrl;
        this.updateNavigation(toUrl);
        return data;
      }
    } catch (error) {
      console.error('Error recording URL change:', error);
    }
  }

  async recordFields(url, fields, pageType = 'detail', listingContainer = null, itemCount = null) {
    if (!this.isRecording) return;

    const currentDepth = this.getCurrentDepth();
    console.log('📝 Recording fields at depth:', currentDepth);

    try {
      const response = await fetch(`${API_BASE}/navigation/record-fields`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({
          url: url,
          fields: fields.map(field => ({
            name: field.name || field.tag?.tag_name,
            selector: field.selector,
            selector_type: field.selector_type || 'xpath',
            attribute: field.attribute || 'text',
            // FIX: Preserve per-field depth so backend routes depth-0 fields
            // to list-item extraction and depth-1 to detail page extraction.
            // Previously stripped here, causing all fields to default to depth-0.
            depth: field.depth ?? currentDepth,
            extraction_type: field.extraction_type || 'standard',
            selection_url: field.selection_url || url,
            container_scope: field.container_scope || (field.depth === 0 ? 'item' : 'detail'),
            extraction_mode: field.extraction_mode || (field.depth === 0 ? 'list' : 'detail'),
          })),
          page_type: pageType,
          listing_container: listingContainer,
          depth: currentDepth
        })
      });

      if (response.ok) {
        const data = await response.json();
        console.log('📝 Recorded fields:', data);
        return data;
      }
    } catch (error) {
      console.error('Error recording fields:', error);
    }
  }

  async recordListingContainer(url, containerSelector, itemCount) {
    if (!this.isRecording) return;

    try {
      const response = await fetch(`${API_BASE}/navigation/record-listing`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({
          url: url,
          container_selector: containerSelector,
          item_count: itemCount
        })
      });

      if (response.ok) {
        const data = await response.json();
        console.log('📝 Recorded listing container:', data);
        return data;
      }
    } catch (error) {
      console.error('Error recording listing container:', error);
    }
  }

  async getSummary() {
    try {
      const response = await fetch(`${API_BASE}/navigation/summary/${this.sessionId}`);
      if (response.ok) {
        return await response.json();
      }
    } catch (error) {
      console.error('Error getting navigation summary:', error);
    }
    return null;
  }

  async generateTemplate(startUrl, name = null) {
    try {
      const response = await fetch(`${API_BASE}/navigation/generate-template`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-Session-ID': this.sessionId
        },
        body: JSON.stringify({
          start_url: startUrl,
          name: name || `Template ${new Date().toLocaleString()}`
        })
      });

      if (response.ok) {
        const data = await response.json();
        console.log('📋 Generated template:', data);
        return data;
      }
    } catch (error) {
      console.error('Error generating template:', error);
      throw error;
    }
  }

  async previewTemplate(template, maxItems = 3, storageState = null) {
    try {
      const response = await fetch(`${API_BASE}/navigation/preview`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          template: template,
          max_items: maxItems,
          sample_preview: true,
          storage_state: storageState
        })
      });

      if (response.ok) {
        return await response.json();
      }
    } catch (error) {
      console.error('Error previewing template:', error);
      throw error;
    }
  }

  async executeTemplate(template, maxItems = null, storageState = null) {
    try {
      const response = await fetch(`${API_BASE}/navigation/replay`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          template: template,
          max_items: maxItems,
          storage_state: storageState
        })
      });

      if (response.ok) {
        const data = await response.json();
        console.log('🚀 Template execution started:', data);
        return data;
      }
    } catch (error) {
      console.error('Error executing template:', error);
      throw error;
    }
  }

  async getJobStatus(jobId) {
    try {
      const response = await fetch(`${API_BASE}/navigation/jobs/${jobId}/status`);
      if (response.ok) {
        return await response.json();
      }
    } catch (error) {
      console.error('Error getting job status:', error);
    }
    return null;
  }

  async getJobResults(jobId) {
    try {
      const response = await fetch(`${API_BASE}/navigation/jobs/${jobId}/results`);
      if (response.ok) {
        return await response.json();
      }
    } catch (error) {
      console.error('Error getting job results:', error);
    }
    return null;
  }
}

// Export singleton instance
export default new NavigationRecorder();
