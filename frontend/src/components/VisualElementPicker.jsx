import React, { useState, useEffect, useRef } from "react";
import "./VisualElementPicker.css";
import navigationRecorder from "../services/navigationRecorder";
import LiveBrowser from "./LiveBrowser";

const API_BASE = process.env.REACT_APP_API_BASE || "http://localhost:8001/api";

export default function VisualElementPicker({ url, onElementsSelected, onBack, existingElements = [], storageState = null }) {
  const iframeRef = useRef(null);

  const [pageHtml, setPageHtml] = useState(null);
  const [loading, setLoading] = useState(false);
  const [selectedElements, setSelectedElements] = useState(existingElements);
  const [usePlaywright, setUsePlaywright] = useState(false);
  // Load pages inside the user's own Chrome (started with
  // --remote-debugging-port=9222) so sites that only serve data to a
  // trusted, logged-in session render the same page they see.
  const [useUserChrome, setUseUserChrome] = useState(false);
  // Live mode streams a real browser page and forwards input to it, so the
  // site behaves normally (search, links, logins, SPA routing). The old
  // snapshot iframe stays available for sites where streaming is overkill.
  const [liveMode, setLiveMode] = useState(true);
  const [error, setError] = useState(null);
  const [warning, setWarning] = useState(null);
  const [hoveredElementInfo, setHoveredElementInfo] = useState(null);
  const [selectionEnabled, setSelectionEnabled] = useState(false);
  const [pickerReady, setPickerReady] = useState(false);
  const [showTagModal, setShowTagModal] = useState(false);
  const [pendingElement, setPendingElement] = useState(null);
  const [tagName, setTagName] = useState('');
  const [tagAttribute, setTagAttribute] = useState('text');
  const [history, setHistory] = useState([url]);
  const [historyIndex, setHistoryIndex] = useState(0);
  const [isRecordingNavigation, setIsRecordingNavigation] = useState(false);
  const [currentDepth, setCurrentDepth] = useState(0);
  const [detectedContainer, setDetectedContainer] = useState(null);
  const [detectedItemCount, setDetectedItemCount] = useState(0);
  // Containers detected on depth-0 (root/list) page — used to build mainPattern
  const [rootPageContainers, setRootPageContainers] = useState(null);

  const colors = ['#3b82f6', '#10b981', '#f59e0b', '#ef4444', '#8b5cf6', '#ec4899', '#06b6d4', '#84cc16'];

  // Initialize navigation recording when component mounts
  useEffect(() => {
    if (url) {
      navigationRecorder.startRecording(url);
      setIsRecordingNavigation(true);
      // Record initial URL
      navigationRecorder.recordFields(url, [], 'root');
    }
    return () => {
      navigationRecorder.stopRecording();
    };
  }, [url]);

  // Keep focus in parent window
  useEffect(() => {
    const forceFocus = () => window.focus();
    window.addEventListener("blur", forceFocus);
    return () => window.removeEventListener("blur", forceFocus);
  }, []);

  // Load page when URL or toggle changes (snapshot mode only - in live mode the
  // page is loaded by the streaming session instead)
  useEffect(() => {
    if (!url || liveMode) return;

    const controller = new AbortController();
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      setWarning(null);
      setPageHtml(null);
      setPickerReady(false);

      fetch(`${API_BASE}/load-page-for-selection`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url,
          use_playwright: usePlaywright,
          use_user_chrome: useUserChrome,
          force_wait: false, // FAST MODE: Default to false for browser-like speed
          storage_state: storageState
        }),
        signal: controller.signal
      })
        .then(async (res) => {
          if (!res.ok) throw new Error("Load failed");
          return res.json();
        })
        .then((data) => {
          setPageHtml(data.html);
          // The site may answer a direct request with an empty document
          // (anti-bot blocking). Surface the backend's explanation instead of
          // leaving the user staring at a blank iframe.
          setWarning(data.warning || null);
          // Capture detected item count from backend container detection
          if (data.detected_containers && data.detected_containers.length > 0) {
            setDetectedItemCount(data.detected_containers[0].count || 0);
            // FIX: Store root-page containers so mainPattern can be built when
            // user later selects fields on a detail page. Without this fix,
            // mainPattern was always null and the backend couldn't find items.
            if (currentDepth === 0) {
              setRootPageContainers(data.detected_containers);
            }
          } else {
            setDetectedItemCount(0);
            if (currentDepth === 0) setRootPageContainers(null);
          }
        })
        .catch((err) => {
          if (err.name !== "AbortError") {
            setError("Failed to load URL. Try Playwright mode.");
          }
        })
        .finally(() => setLoading(false));
    }, 500);

    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [url, usePlaywright, useUserChrome, liveMode]);

  useEffect(() => {
    const handler = (event) => {
      if (!event.data) return;

      if (event.data.type === "PICKER_READY") {
        setPickerReady(true);
      }

      if (event.data.type === "ELEMENT_CLICKED") {
        processSelectionFromData(event.data.elementInfo);
      }

      if (event.data.type === "NAVIGATION") {
        if (selectionEnabled) return;
        console.log("📨 Navigation message received:", event.data.url);
        // Pass clicked + container selectors for ground-truth container recording
        handleInternalNavigation(
          event.data.url,
          false,
          event.data.clickedSelector || null,
          event.data.elementText || null,
          event.data.containerSelector || null
        );
      }
    };

    window.addEventListener("message", handler);
    return () => window.removeEventListener("message", handler);
  }, [selectionEnabled]);

  // Effect to write HTML to iframe
  useEffect(() => {
    if (pageHtml && iframeRef.current) {
      // Reset picker ready state
      setPickerReady(false);

      try {
        // Use srcdoc for better same-origin consistency
        iframeRef.current.srcdoc = pageHtml;
        console.log("📝 HTML set via srcdoc");
      } catch (err) {
        console.error("❌ Iframe srcdoc error:", err);
      }
    }
  }, [pageHtml]);

  const processSelectionFromData = async (elementInfo) => {
    console.log('🎯 Processing selection:', elementInfo.tag);

    // Auto-detect best attribute and field type
    let initialAttribute = 'text';
    let detectedType = 'text';

    if (elementInfo.tag === 'img') {
      initialAttribute = 'src';
      detectedType = 'image';
    } else if (elementInfo.tag === 'a') {
      // Check if it's a maps link → auto-select coordinates
      const href = elementInfo.href || elementInfo.data_attributes?.['data-original-href'] || '';
      if (/google\.com\/maps|maps\.google|geo:|ll=|query=.*\d+\.\d+/i.test(href)) {
        initialAttribute = 'coordinates_url';
        detectedType = 'coordinates';
      } else {
        initialAttribute = 'href';
        detectedType = 'link';
      }
    } else if (elementInfo.tag === 'button' || elementInfo.tag === 'span' || elementInfo.tag === 'div') {
      // Check for clipboard-style buttons
      const classes = (elementInfo.classes || []).join(' ').toLowerCase();
      const text = (elementInfo.text_preview || '').toLowerCase();
      if (/copy|clipboard/.test(classes) || /copy|clipboard/.test(text)) {
        initialAttribute = 'clipboard';
        detectedType = 'clipboard';
      } else {
        detectedType = 'text';
      }
    } else {
      detectedType = 'text';
    }

    // Non-blocking real-time preview (loads after modal opens)
    getRealTimePreview(elementInfo, initialAttribute).then(previewResult => {
      setPendingElement(prev => prev && prev.selector === elementInfo.selector ? { ...prev, preview: previewResult } : prev);
    });

    setHoveredElementInfo(null);
    setPendingElement({ ...elementInfo, preview: { loading: true }, detectedType });
    setTagAttribute(initialAttribute);
    setTagName('');
    setShowTagModal(true);
    setSelectionEnabled(false);
  };

  const getRealTimePreview = async (elementInfo, attribute = 'text') => {
    try {
      // Use single-element preview endpoint for real-time tag modal preview
      const response = await fetch(`${API_BASE}/preview-element-data`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: history[historyIndex] || url,
          selector: elementInfo.selector,
          attribute: attribute,
          sample_size: 5,
          storage_state: storageState
        })
      });

      if (!response.ok) return { skipped: true, error: response.status };

      const data = await response.json();
      return data;
    } catch (err) {
      console.warn("⚠️ Preview fetch failed:", err);
      return { skipped: true, error: err.message };
    }
  };

  const handleShieldMouseMove = (e) => {
    if (!selectionEnabled || !iframeRef.current) return;

    try {
      const iframe = iframeRef.current;
      const rect = iframe.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;

      const doc = iframe.contentDocument || iframe.contentWindow.document;
      if (!doc) return;

      const element = doc.elementFromPoint(x, y);
      if (!element || element === doc.documentElement || element === doc.body) {
        setHoveredElementInfo(null);
        return;
      }

      // Get element info locally since we have direct DOM access to srcdoc
      const elementRect = element.getBoundingClientRect();
      const info = {
        tag: element.tagName.toLowerCase(),
        id: element.id,
        selector: generateSelectorLocal(element),
        position: {
          top: elementRect.top,
          left: elementRect.left,
          width: elementRect.width,
          height: elementRect.height
        },
        text_preview: element.textContent?.trim().substring(0, 100)
      };

      setHoveredElementInfo(info);
    } catch (err) {
      console.error("Shield MouseMove Error:", err);
    }
  };

  const handleShieldClick = (e) => {
    if (!selectionEnabled || !hoveredElementInfo) return;
    e.preventDefault();
    e.stopPropagation();
    processSelectionFromData(hoveredElementInfo);
  };

  const handleShieldScroll = (e) => {
    // Prevent the outer page from scrolling when scrolling inside the iframe shield
    e.preventDefault();
    e.stopPropagation();

    if (!iframeRef.current) return;
    try {
      const doc = iframeRef.current.contentDocument || iframeRef.current.contentWindow.document;
      if (doc && doc.documentElement) {
        doc.documentElement.scrollTop += e.deltaY;
        doc.documentElement.scrollLeft += e.deltaX;
      }
    } catch (err) {
      console.error("Shield Scroll Error:", err);
    }
  };

  function generateSelectorLocal(element) {
    /**
     * Generate a stable, container-relative XPath for an element.
     *
     * Priority order:
     * 1. Stable data attributes (data-testid, itemprop)
     * 2. Semantic class names (title, name, price, phone, etc.)
     * 3. Non-hash class names on the element itself
     * 4. Nearest stable ancestor ID + short relative path
     * 5. Parent class + tag + position
     * 6. Last resort: tag + position
     *
     * JSX hash classes (jsx-xxxxx) are always skipped.
     */
    function isStableClass(c) {
      if (!c || c.length < 2) return false;
      if (/[0-9]{5,}/.test(c)) return false;         // long number sequences
      if (/[a-f0-9]{8,}/i.test(c)) return false;     // hex hashes
      if (/^(jsx|css|sc|emotion|gen)-/i.test(c)) return false; // framework prefixes
      return true;
    }
    function isSemanticClass(c) {
      return /price|title|name|rating|brand|result|product|item|card|offer|deal|desc|review|address|phone|contact|heading|star|review|location|category/i.test(c);
    }

    function getXPath(el) {
      if (!el || el.nodeType !== 1) return '';
      const tag = el.tagName.toLowerCase();

      // P1: Stable ID on the element itself
      if (el.id && isStableClass(el.id) && el.id.length > 2) {
        return `//*[@id="${el.id}"]`;
      }

      // P2: Stable data attributes
      const stableAttrs = ['data-testid', 'data-test', 'data-component-type', 'itemprop', 'data-id'];
      for (const attr of stableAttrs) {
        const val = el.getAttribute(attr);
        if (val && val.length < 60 && !/[0-9]{8,}/.test(val)) {
          return `//${tag}[@${attr}="${val}"]`;
        }
      }

      // P3: Semantic class on this element
      if (el.className && typeof el.className === 'string') {
        const stableClasses = el.className.split(' ').filter(isStableClass);
        const semantic = stableClasses.find(isSemanticClass);
        if (semantic) return `//${tag}[contains(@class,"${semantic}")]`;

        // P3b: Any stable class (non-semantic but not hash)
        // Prefer using multiple classes for specificity
        if (stableClasses.length >= 2) {
          const cond = stableClasses.slice(0, 2).map(c => `contains(@class,"${c}")`).join(' and ');
          return `//${tag}[${cond}]`;
        }
        if (stableClasses.length === 1) {
          return `//${tag}[contains(@class,"${stableClasses[0]}")]`;
        }
      }

      // P4: Nearest stable ancestor ID + short relative path
      let ancestor = el.parentElement;
      let d = 0;
      while (ancestor && d < 8 && ancestor.tagName !== 'HTML') {
        if (ancestor.id && isStableClass(ancestor.id)) {
          // Build shortest relative path
          const path = [];
          let cur = el;
          while (cur && cur !== ancestor) {
            const t = cur.tagName.toLowerCase();
            let idx = 1;
            let sib = cur.previousElementSibling;
            while (sib) { if (sib.tagName.toLowerCase() === t) idx++; sib = sib.previousElementSibling; }
            path.unshift(`${t}[${idx}]`);
            cur = cur.parentElement;
          }
          return `//*[@id="${ancestor.id}"]/${path.join('/')}`;
        }
        ancestor = ancestor.parentElement;
        d++;
      }

      // P5: Parent stable class + tag + position
      const parent = el.parentElement;
      if (parent && parent.className && typeof parent.className === 'string') {
        const pStable = parent.className.split(' ').filter(isStableClass);
        if (pStable.length > 0) {
          let idx = 1;
          let sib = el.previousElementSibling;
          while (sib) { if (sib.tagName.toLowerCase() === tag) idx++; sib = sib.previousElementSibling; }
          return `//${parent.tagName.toLowerCase()}[contains(@class,"${pStable[0]}")]//${tag}[${idx}]`;
        }
      }

      // P6: Position fallback (last resort)
      let idx = 1;
      let sib = el.previousElementSibling;
      while (sib) { if (sib.tagName.toLowerCase() === tag) idx++; sib = sib.previousElementSibling; }
      return `//${tag}[${idx}]`;
    }

    return getXPath(element) || `//${element.tagName.toLowerCase()}[1]`;
  }

  // A pick coming from the live browser carries the same element shape the
  // iframe picker produced, so the tag modal and everything downstream is reused.
  const handleLivePick = (element, pageUrl) => {
    if (pageUrl && pageUrl !== (history[historyIndex] || url)) {
      registerLiveUrl(pageUrl);
    }
    processSelectionFromData(element);
  };

  // Navigation inside the live page: keep history/depth in step so multi-depth
  // scraping still knows which fields came from a detail page.
  // Sites routinely normalise a URL on load (adding a trailing slash, dropping a
  // default query), which must not look like the user navigated a level deeper.
  const sameLocation = (a, b) => {
    if (!a || !b) return a === b;
    const strip = (u) => u.replace(/#.*$/, "").replace(/\/+$/, "").toLowerCase();
    return strip(a) === strip(b);
  };

  const registerLiveUrl = (newUrl) => {
    setHistory((prev) => {
      const current = prev[prev.length - 1];
      if (sameLocation(current, newUrl)) return prev;
      const next = [...prev, newUrl];
      setHistoryIndex(next.length - 1);
      setCurrentDepth(next.length - 1);
      if (isRecordingNavigation) {
        navigationRecorder.recordUrlChange(current, newUrl, 'navigation');
      }
      return next;
    });
  };

  const handleLiveStatus = ({ loading: isLoading, attachFailed, error: liveError, notice }) => {
    setLoading(!!isLoading);
    if (liveError) setError(liveError);
    if (notice) setWarning(notice);
    if (attachFailed) {
      setWarning("Chrome could not be started, so the built-in browser is being used. Sites that only serve data to a real browser may come up empty.");
    }
  };

  // Internal navigation handler
  const handleInternalNavigation = (newUrl, isBack = false, clickSelector = null, elementText = null, containerSelector = null) => {
    if (!newUrl || newUrl.startsWith('javascript:') || newUrl.startsWith('#')) {
      console.log('🚫 Ignoring invalid navigation:', newUrl);
      return;
    }

    const currentUrl = history[historyIndex] || url;

    // Calculate new depth based on whether we are moving forward or back
    const newDepth = isBack ? Math.max(0, historyIndex - 1) : historyIndex + 1;

    // Record navigation if not going back
    if (!isBack && isRecordingNavigation && currentUrl !== newUrl) {
      if (clickSelector) {
        navigationRecorder.recordClick(currentUrl, newUrl, clickSelector, elementText, containerSelector);
      } else {
        navigationRecorder.recordUrlChange(currentUrl, newUrl, 'navigation');
      }

      console.log('📍 Depth updated to:', newDepth);
    }

    // ALWAYS update the depth to stay in sync with the current page
    setCurrentDepth(isBack ? Math.max(0, historyIndex - 1) : historyIndex + 1);

    setLoading(true);
    setError(null);
    setWarning(null);
    setPageHtml(null); // Clear html to force re-render/loader visibility

    fetch(`${API_BASE}/load-page-for-selection`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: newUrl,
        use_playwright: usePlaywright,
        use_user_chrome: useUserChrome,
        // Reuse the same saved session as the initial load. This used to pass an
        // undefined `cookies` variable, which threw a ReferenceError before the
        // request was sent and left the picker stuck on a blank iframe.
        storage_state: storageState
      })
    })
      .then((res) => {
        if (!res.ok) throw new Error("Load failed");
        return res.json();
      })
      .then((data) => {
        setPageHtml(data.html);
        setWarning(data.warning || null);
        const resolvedUrl = data.final_url || newUrl;
        if (!isBack) {
          const newHistory = history.slice(0, historyIndex + 1);
          newHistory.push(resolvedUrl);
          setHistory(newHistory);
          setHistoryIndex(newHistory.length - 1);
        }
      })
      .catch((err) => {
        console.error("Navigation error:", err);
        setError(`Failed to navigate to: ${newUrl}. Try enabling Playwright mode.`);
      })
      .finally(() => setLoading(false));
  };

  const handleHeaderBack = () => {
    if (historyIndex > 0) {
      const prevUrl = history[historyIndex - 1];
      setHistoryIndex(historyIndex - 1);
      handleInternalNavigation(prevUrl, true);
    }
  };

  const confirmSelectors = async () => {
    if (selectedElements.length === 0) {
      alert('Please select at least one element.');
      return;
    }

    // Check if we navigated away from the start URL
    const isDetailNavigation = (history.length > 1 && (historyIndex > 0 || history[historyIndex] !== history[0]));
    const listingUrl = history[0];
    const currentDetailUrl = history[historyIndex] || url;

    console.log("📍 Navigation Check:", { isDetailNavigation, listingUrl, currentDetailUrl });

    // Record fields for current page
    if (isRecordingNavigation) {
      const fields = selectedElements.map(elem => ({
        name: elem.tag?.tag_name || elem.name,
        selector: elem.selector,
        selector_type: elem.selector_type || 'xpath',
        attribute: elem.attribute || 'text',
        extraction_type: elem.extraction_type || 'standard',
        depth: elem.depth ?? 0,
        container_scope: elem.container_scope || 'item',
        extraction_mode: elem.extraction_mode || 'list',
        selection_url: elem.selection_url,
      }));

      await navigationRecorder.recordFields(
        currentDetailUrl,
        fields,
        isDetailNavigation ? 'detail' : 'listing',
        null, // listing container - could be detected automatically
        null  // item count - could be detected automatically
      );
    }

    if (onElementsSelected) {
      // FIX: Build mainPattern from stored root-page containers.
      // Previously always null — backend had no container selector and scraped 0 items.
      let mainPattern = null;
      if (isDetailNavigation && rootPageContainers && rootPageContainers.length > 0) {
        const withLinks = rootPageContainers.filter(c => (c.withLinks || 0) > 0);
        const best = withLinks.length > 0 ? withLinks[0] : rootPageContainers[0];
        const containerSel = best.item || best.container || '';
        if (containerSel) {
          mainPattern = { container: containerSel, link: 'a' };
          console.log('✅ mainPattern built from root containers:', mainPattern);
        }
      }
      onElementsSelected(selectedElements, {
        isDetailNavigation,
        listingUrl,
        detailUrl: currentDetailUrl,
        mainPattern
      });
    }
  };

  const toggleSelection = () => {
    const newState = !selectionEnabled;
    setSelectionEnabled(newState);
    if (iframeRef.current?.contentWindow) {
      iframeRef.current.contentWindow.postMessage({
        type: 'TOGGLE_PICKER',
        enabled: newState
      }, '*');
    }
  };

  const handleTagSubmit = () => {
    if (!tagName.trim() || !pendingElement) return;

    const selector = pendingElement.selector || '';

    // Warn on positional-only selectors (picks first element on any page)
    if (selector.match(/^\/\/[a-z]+\[\d+\]$/) || selector === `//a[1]` || selector === `//li[1]` || selector === `//div[1]`) {
      const warning = `⚠️ Generic Selector Detected!\n\n` +
        `Selector: ${selector}\n\n` +
        `This selector extracts the FIRST ${selector.match(/\/\/([a-z]+)/)?.[1] || 'element'} on ANY page, ` +
        `which might not match the element you want on other pages.\n\n` +
        `- Click on text/data rather than generic containers\n` +
        `- Ensure the element has class names or data attributes\n\n` +
        `Continue anyway?`;
      if (!confirm(warning)) return;
    }

    // Warn on JSX hash-class selectors (regenerated on every site build)
    if (/jsx-[a-f0-9]{8,}/i.test(selector)) {
      const warning = `⚠️ Unstable JSX Selector Detected!\n\n` +
        `Selector: ${selector}\n\n` +
        `This contains a JSX build-time hash class that is REGENERATED every time\n` +
        `the site rebuilds — it will silently stop working after the next deploy.\n\n` +
        `Recommended: select a parent element with a stable class (e.g. 'btn-call').\n\n` +
        `Continue anyway?`;
      if (!confirm(warning)) return;
    }

    // Record which URL this field was selected from
    const selectionUrl = history[historyIndex] || url;
    // Field ownership: depth-0 = list page item scope, depth>0 = detail page scope
    const fieldDepth = currentDepth;
    const containerScope = fieldDepth === 0 ? 'item' : 'detail';
    const extractionMode = fieldDepth === 0 ? 'list' : 'detail';

    // Derive real attribute and extraction_type from merged attribute value
    let realAttribute = tagAttribute;
    let extractionType = 'standard';
    if (tagAttribute === 'coordinates_url') {
      extractionType = 'coordinates';
    } else if (tagAttribute === 'clipboard') {
      extractionType = 'clipboard';
    } else if (tagAttribute === 'whatsapp_url') {
      extractionType = 'whatsapp';
    }

    const newElement = {
      selector: pendingElement.selector,
      selector_type: 'xpath',
      attribute: realAttribute,
      tag: {
        tag_name: tagName.trim(),
        tag_color: colors[selectedElements.length % colors.length]
      },
      // Field ownership model — tells backend how to extract this field
      name: tagName.trim(),
      depth: fieldDepth,
      container_scope: containerScope,
      extraction_mode: extractionMode,
      selection_url: selectionUrl,
      elementInfo: pendingElement,
      extraction_type: extractionType,
      // Position of the clicked element among its selector's matches, so the
      // backend extracts the value the user saw previewed rather than match 0.
      match_index: pendingElement.match_index,
      match_count: pendingElement.match_count,
      index: selectedElements.length
    };

    setSelectedElements([...selectedElements, newElement]);
    setShowTagModal(false);
    setTagName('');
    setTagAttribute('text');
    setPendingElement(null);

    setSelectionEnabled(true);
    if (iframeRef.current?.contentWindow) {
      iframeRef.current.contentWindow.postMessage({
        type: 'TOGGLE_PICKER',
        enabled: true
      }, '*');
    }
  };

  const removeElement = (index) => {
    setSelectedElements(selectedElements.filter((_, i) => i !== index));
  };

  // Drag and drop reordering
  const [draggedIndex, setDraggedIndex] = useState(null);

  const handleDragStart = (e, index) => {
    setDraggedIndex(index);
    e.dataTransfer.effectAllowed = 'move';
    e.dataTransfer.setData('text/plain', index.toString());
  };

  const handleDragOver = (e, index) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
  };

  const handleDrop = (e, dropIndex) => {
    e.preventDefault();
    if (draggedIndex === null || draggedIndex === dropIndex) return;

    const newElements = [...selectedElements];
    const draggedItem = newElements[draggedIndex];
    newElements.splice(draggedIndex, 1);
    newElements.splice(dropIndex, 0, draggedItem);
    setSelectedElements(newElements);
    setDraggedIndex(null);
  };

  const handleDragEnd = () => {
    setDraggedIndex(null);
  };

  const injectPickerScript = () => {
    if (!iframeRef.current || !iframeRef.current.contentWindow) return;
    try {
      const doc = iframeRef.current.contentDocument || iframeRef.current.contentWindow.document;
      if (!doc) return;

      if (!doc.body) {
        setTimeout(injectPickerScript, 500);
        return;
      }

      const existing = doc.getElementById('antigravity-picker-script');
      if (existing) existing.remove();

      const script = doc.createElement('script');
      script.id = 'antigravity-picker-script';
      script.textContent = elementPickerScript;
      doc.body.appendChild(script);

      if (selectionEnabled) {
        setTimeout(() => {
          try {
            iframeRef.current.contentWindow.postMessage({
              type: 'TOGGLE_PICKER',
              enabled: true
            }, '*');
          } catch (e) { }
        }, 100);
      }
    } catch (e) {
      console.warn('⚠️ Direct script injection limited:', e);
    }
  };

  return (
    <div className="visual-picker-root">
      {/* Toolbar */}
      <div className="toolbar">
        <div className="toolbar-section">
          <strong>Visual Element Picker</strong>
          <span className="info-text">Click elements on the page to select them</span>
        </div>

        <div className="toolbar-section">
          <label className="toggle" title="Streams a real browser page and forwards your clicks and typing to it, so the site works normally">
            <input
              type="checkbox"
              checked={liveMode}
              onChange={(e) => setLiveMode(e.target.checked)}
            />
            <span>Live browser (full site functionality)</span>
          </label>

          {!liveMode && (
            <label className="toggle">
              <input
                type="checkbox"
                checked={usePlaywright}
                onChange={(e) => setUsePlaywright(e.target.checked)}
              />
              <span>Use Playwright (for JS-heavy sites)</span>
            </label>
          )}

          {!liveMode && (
            <label className="toggle" title="Loads pages inside a real Chrome profile the backend manages, which sites serve normally">
              <input
                type="checkbox"
                checked={useUserChrome}
                onChange={(e) => setUseUserChrome(e.target.checked)}
              />
              <span>Use real Chrome</span>
            </label>
          )}

          <button
            className={`toggle-btn ${selectionEnabled ? 'active' : ''}`}
            onClick={toggleSelection}
            disabled={!liveMode && !pageHtml}
          >
            👆 {selectionEnabled ? 'Disable' : 'Enable'} Selection
          </button>
        </div>

        <div className="toolbar-section">
          {/* Action buttons unified here */}
        </div>
      </div>

      <div className="usage-guide">
        {selectionEnabled ? (
          <div className="guide-step highlight">
            📍 <strong>Selection Active:</strong> Hover and click to tag elements.
          </div>
        ) : (
          <div className="guide-step">
            🧭 <strong>Browse Mode:</strong> Navigate the site normally, then click <b>Enable Selection</b> to pick.
          </div>
        )}
        <button className="guide-close" onClick={() => {
          setSelectionEnabled(false);
        }}>Cancel</button>
      </div>

      {/* Selected Elements Panel */}
      {selectedElements.length > 0 && (
        <div className="selected-panel">
          <h3>Selected Fields ({selectedElements.length}) - Drag to reorder</h3>
          <div className="selected-list">
            {selectedElements.map((elem, idx) => (
              <div
                key={idx}
                className={`selected-item ${draggedIndex === idx ? 'dragging' : ''}`}
                draggable
                onDragStart={(e) => handleDragStart(e, idx)}
                onDragOver={(e) => handleDragOver(e, idx)}
                onDrop={(e) => handleDrop(e, idx)}
                onDragEnd={handleDragEnd}
              >
                <div className="order-badge">{idx + 1}</div>
                <div className="drag-handle">⋮⋮</div>
                <div
                  className="element-tag"
                  style={{ backgroundColor: elem.tag.tag_color }}
                >
                  {elem.tag.tag_name}
                </div>
                <div className="element-info">
                  <code>{elem.selector}</code>
                  <div className="tag-badges">
                    <span className="attribute-badge">{elem.attribute}</span>
                    <span className="value-preview-badge">
                      {elem.elementInfo?.values?.[elem.attribute]
                        || (elem.attribute === 'text' ? elem.elementInfo?.text_preview : null)
                        || elem.elementInfo?.preview?.sample_data?.[0]
                        || "Waiting/Not found"}
                    </span>
                  </div>
                </div>
                <button onClick={() => removeElement(idx)} className="remove-btn">
                  ×
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {loading && <div className="status">⏳ Loading page…</div>}
      {error && <div className="error">❌ {error}</div>}
      {warning && !loading && <div className="warning">⚠️ {warning}</div>}

      {/* Live browser: a real page, streamed, with input forwarded to it */}
      {liveMode && (
        <LiveBrowser
          url={url}
          useUserChrome={true}
          storageState={storageState}
          selectionEnabled={selectionEnabled}
          depth={currentDepth}
          onElementPicked={handleLivePick}
          onUrlChange={registerLiveUrl}
          onStatus={handleLiveStatus}
        />
      )}

      {/* Page Preview (snapshot mode) */}
      {!liveMode && pageHtml && (
        <div className="iframe-wrapper">
          <div className="iframe-header">
            <div className="header-left">
              <button
                className="header-back-btn"
                onClick={handleHeaderBack}
                disabled={historyIndex === 0}
                title="Go Back"
              >
                ⬅️ Back
              </button>
              <span title={history[historyIndex] || url}>
                🌐 {(history[historyIndex] || url).length > 40
                  ? (history[historyIndex] || url).substring(0, 40) + '...'
                  : (history[historyIndex] || url)}
              </span>
              {/* Depth breadcrumb */}
              {currentDepth > 0 && (
                <span style={{
                  background: '#10b981', color: 'white', borderRadius: '12px',
                  padding: '2px 10px', fontSize: '11px', fontWeight: 600
                }}>
                  Depth {currentDepth} (detail page)
                </span>
              )}
              {/* Item count badge – shown on list page */}
              {currentDepth === 0 && detectedItemCount > 0 && (
                <span style={{
                  background: '#3b82f6', color: 'white', borderRadius: '12px',
                  padding: '2px 10px', fontSize: '11px', fontWeight: 600
                }}>
                  ✓ {detectedItemCount} items detected
                </span>
              )}
              <button
                className="header-refresh-btn"
                onClick={() => {
                  const currentUrl = history[historyIndex] || url;
                  console.log("🔄 Refreshing page:", currentUrl);
                  handleInternalNavigation(currentUrl, true); // Treat as 'back' to avoid adding to history
                }}
                title="Refresh Page"
              >
                🔄
              </button>
            </div>
            {selectionEnabled ? (
              <div className="selection-active-indicator">
                <span className="pulse-dot"></span>
                <strong>Selection Mode Active</strong> - Hover & Click any item on the page below
              </div>
            ) : (
              <div className="browse-indicator">
                <strong>Browse Mode</strong> - Click links to navigate, then click "Enable Selection" to pick
              </div>
            )}
          </div>

          <div className="iframe-content-container">
            <iframe
              ref={iframeRef}
              title="preview"
              onLoad={() => {
                console.log('🖼️ Iframe loaded');

                // Clean up messy elements that block selection
                try {
                  const doc = iframeRef.current.contentDocument || iframeRef.current.contentWindow.document;
                  if (doc) {
                    // Fix z-index for fixed elements so picker highlighting works better
                    doc.querySelectorAll('*').forEach(el => {
                      const style = window.getComputedStyle(el);
                      if (style.position === 'fixed' && parseInt(style.zIndex) > 1000) {
                        el.style.zIndex = '900';
                      }
                    });
                  }
                } catch (e) {
                  console.warn("Could not clean iframe DOM (cross-origin or blocked)");
                }

                // Inject the picker script immediately
                injectPickerScript();
                setPickerReady(true);

                // Blank page check - increased delay for dynamic sites
                setTimeout(() => {
                  try {
                    const doc = iframeRef.current.contentDocument || iframeRef.current.contentWindow.document;
                    const textLength = doc.body?.innerText?.trim().length || 0;
                    if (textLength < 50 && !loading) {
                      console.warn("⚠️ Page appears to be blank (text length: " + textLength + ")");
                      if (!usePlaywright) {
                        setError("Page appears blank. Try enabling 'Playwright mode' in the toolbar above.");
                      } else if (!warning) {
                        // Playwright mode is already on, so the site itself served
                        // nothing. Say so rather than showing an empty white frame.
                        setError("This page rendered blank — the site returned no content for this URL. Open the site's home page and browse to the listing instead.");
                      }
                    }
                  } catch (e) {
                    console.warn("Blank check skipped (cross-origin)");
                  }
                }, 4000);
              }}
              sandbox="allow-scripts allow-same-origin allow-forms allow-modals allow-popups"
            />

            {selectionEnabled && !showTagModal && (
              <div
                className="selection-shield"
                onMouseMove={handleShieldMouseMove}
                onClick={handleShieldClick}
                onWheel={handleShieldScroll}
                onMouseLeave={() => setHoveredElementInfo(null)}
              />
            )}

            {selectionEnabled && hoveredElementInfo && (
              <div
                className="parent-highlight"
                style={{
                  top: hoveredElementInfo.position.top,
                  left: hoveredElementInfo.position.left,
                  width: hoveredElementInfo.position.width,
                  height: hoveredElementInfo.position.height
                }}
              >
                <div className="parent-info-box">
                  <strong>{hoveredElementInfo.tag}</strong> {hoveredElementInfo.id ? `#${hoveredElementInfo.id}` : ''}
                  <code>{hoveredElementInfo.selector}</code>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Tag Modal */}
      {showTagModal && pendingElement && (
        <div
          className="modal-overlay"
          onClick={() => {
            setShowTagModal(false);
            setPendingElement(null);
            setTagName('');
            setTagAttribute('text');
            setSelectionEnabled(true);
            if (iframeRef.current?.contentWindow) {
              iframeRef.current.contentWindow.postMessage({
                type: 'TOGGLE_PICKER',
                enabled: true
              }, '*');
            }
          }}
        >
          <div className="modal-content" onClick={(e) => e.stopPropagation()}>
            {/* Gradient Header */}
            <div className="modal-header">
              <div className="modal-header-icon">🏷️</div>
              <div className="modal-header-text">
                <h3>Tag This Element</h3>
                <span className="modal-header-sub">
                  {pendingElement.tag?.toUpperCase() || 'ELEMENT'}
                  {pendingElement.id ? ` #${pendingElement.id}` : ''}
                </span>
              </div>
            </div>

            {/* Element Preview Card */}
            <div className="modal-preview-card">
              <div className="preview-selector">
                <span className="preview-label">Selector</span>
                <code>{pendingElement.selector}</code>
              </div>
              <div className="preview-text">
                <span className="preview-label">Preview ({tagAttribute})</span>
                <span className="text-preview">
                  {pendingElement.preview?.loading ? (
                    <span className="loading-dots">Extracting real-time preview...</span>
                  ) : (
                    (() => {
                      // What the user actually clicked. Anything derived from the
                      // selector can land on a different row, which is exactly the
                      // mismatch that made this modal untrustworthy.
                      const own = pendingElement.values?.[tagAttribute];
                      if (own) return own;

                      // Show preview for coordinates_url and clipboard attributes
                      if (tagAttribute === 'coordinates_url') {
                        const val = pendingElement.preview?.sample_data?.[0];
                        if (val && typeof val === 'string' && /[\d.]+,[\d.]+/.test(val)) {
                          return val;
                        } else {
                          return <span className="error-text">No coordinates url data found in this element</span>;
                        }
                      } else if (tagAttribute === 'clipboard') {
                        const val = pendingElement.preview?.sample_data?.[0];
                        if (val && typeof val === 'string' && val.length > 0) {
                          return val;
                        } else {
                          return <span className="error-text">No clipboard data found in this element</span>;
                        }
                      } else if (tagAttribute === 'whatsapp_url') {
                        const val = pendingElement.preview?.sample_data?.[0];
                        if (val && typeof val === 'string' && val.length > 0) {
                          return val;
                        } else {
                          return <span className="error-text">No WhatsApp number found (tried scanning, clicking & following redirects)</span>;
                        }
                      } else if (tagAttribute === 'text') {
                        return pendingElement.preview?.sample_data?.[0] || pendingElement.text_preview || "No text found";
                      } else if (tagAttribute === 'href') {
                        return pendingElement.preview?.sample_data?.[0] || pendingElement.href || "No link found";
                      } else {
                        return pendingElement.preview?.sample_data?.[0] || <span className="error-text">No {tagAttribute.replace('_', ' ')} data found in this element</span>;
                      }
                    })()
                  )}
                </span>
              </div>
              <div className="preview-badges">
                <span className={`scope-badge ${currentDepth === 0 ? 'list' : 'detail'}`}>
                  {currentDepth === 0 ? '📋 List page' : '📄 Detail page'}
                </span>
                <span className={`scope-badge ${currentDepth === 0 ? 'container' : 'fullpage'}`}>
                  {currentDepth === 0 ? '📦 Container-scoped' : '🌐 Full-page'}
                </span>
                {/jsx-[a-f0-9]{8,}/i.test(pendingElement.selector || '') && (
                  <span className="scope-badge warning">⚠️ Unstable JSX class</span>
                )}
              </div>
            </div>

            {/* Form */}
            <div className="modal-form">
              <div className="form-group">
                <label>Field Name</label>
                <input
                  type="text"
                  value={tagName}
                  onChange={(e) => setTagName(e.target.value)}
                  placeholder="e.g., Title, Price, Phone Number"
                  autoFocus
                  onKeyPress={(e) => {
                    if (e.key === 'Enter') handleTagSubmit();
                  }}
                />
              </div>
              <div className="form-group">
                <label>Attribute</label>
                <select
                  value={tagAttribute}
                  onChange={async (e) => {
                    const newAttr = e.target.value;
                    setTagAttribute(newAttr);
                    // Refresh preview for new attribute
                    const updatedPreview = await getRealTimePreview(pendingElement, newAttr);
                    setPendingElement(prev => ({ ...prev, preview: updatedPreview }));
                  }}
                >
                  <optgroup label="Standard">
                    <option value="text">📝 Text Content</option>
                    <option value="href">🔗 Link (href)</option>
                    <option value="src">🖼️ Image Source (src)</option>
                    <option value="innerHTML">📄 Full HTML (innerHTML)</option>
                  </optgroup>
                  <optgroup label="Special Extraction">
                    <option value="coordinates_url">📍 Coordinates from URL</option>
                    <option value="whatsapp_url">💬 WhatsApp Number</option>
                    <option value="phone_reveal">📞 Phone (Auto-Reveal)</option>
                    <option value="clipboard">📋 Clipboard Data (copy button)</option>
                  </optgroup>
                </select>
                {tagAttribute === 'coordinates_url' && (
                  <p className="form-hint">
                    Extracts lat/lng coordinates from Google Maps URLs or similar map links.
                  </p>
                )}
                {tagAttribute === 'phone_reveal' && (
                  <p className="form-hint">
                    Clicks "Show Number" buttons and extracts phone numbers from modals/popups.
                  </p>
                )}
                {tagAttribute === 'whatsapp_url' && (
                  <p className="form-hint">
                    Clicks button to capture destination URL and extracts the WhatsApp number.
                  </p>
                )}
                {tagAttribute === 'clipboard' && (
                  <p className="form-hint">
                    Clicks copy-to-clipboard buttons and extracts the copied data.
                  </p>
                )}

              </div>
            </div>

            {/* Actions */}
            <div className="modal-actions">
              <button
                className="btn-secondary"
                onClick={() => {
                  setShowTagModal(false);
                  setPendingElement(null);
                  setTagName('');
                  setTagAttribute('text');
                  setSelectionEnabled(true);
                  if (iframeRef.current?.contentWindow) {
                    iframeRef.current.contentWindow.postMessage({
                      type: 'TOGGLE_PICKER',
                      enabled: true
                    }, '*');
                  }
                }}
              >
                Cancel
              </button>
              <button
                className="btn-primary"
                onClick={handleTagSubmit}
                disabled={!tagName.trim()}
              >
                ✓ Add Element
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Bottom Actions */}
      <div className="bottom-actions">
        <button onClick={onBack} className="btn btn-secondary">
          ← Back
        </button>
        <button
          onClick={confirmSelectors}
          className="btn btn-primary"
          disabled={selectedElements.length === 0}
        >
          {`Continue with ${selectedElements.length || 0} fields →`}
        </button>
      </div>
    </div >
  );
}

// Element picker script to be injected into iframe
const elementPickerScript = `
(function() {
  'use strict';
  
  let isPickerEnabled = false;
  let hoveredElement = null;
  let highlightOverlay = null;
  let infoBox = null;

  function createHighlightOverlay() {
    if (highlightOverlay) return;
    
    highlightOverlay = document.createElement('div');
    highlightOverlay.id = 'element-picker-highlight';
    highlightOverlay.style.cssText = \`
      position: absolute;
      pointer-events: none;
      border: 2px solid #3b82f6;
      background: rgba(59, 130, 246, 0.1);
      z-index: 999999;
      transition: all 0.05s ease-out;
      box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.3), 0 0 15px rgba(59, 130, 246, 0.5);
      border-radius: 4px;
      animation: target-pulse 1s infinite;
    \`;
    const style = document.createElement('style');
    style.innerHTML = \`
      @keyframes target-pulse {
        0% { border-color: #3b82f6; box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.3); }
        50% { border-color: #60a5fa; box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.5); }
        100% { border-color: #3b82f6; box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.3); }
      }
    \`;
    document.head.appendChild(style);
    document.body.appendChild(highlightOverlay);
  }

  function createInfoBox() {
    if (infoBox) return;
    
    infoBox = document.createElement('div');
    infoBox.id = 'element-picker-info';
    infoBox.style.cssText = \`
      position: fixed;
      top: 10px;
      left: 10px;
      background: linear-gradient(135deg, #3b82f6 0%, #2563eb 100%);
      color: white;
      padding: 12px 16px;
      border-radius: 8px;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      font-size: 13px;
      z-index: 1000000;
      max-width: 400px;
      box-shadow: 0 4px 20px rgba(0,0,0,0.3);
      line-height: 1.5;
      pointer-events: none;
    \`;
    document.body.appendChild(infoBox);
  }

  function getElementInfo(element) {
    const rect = element.getBoundingClientRect();
    const classes = element.className ? 
      (typeof element.className === 'string' ? 
        element.className.split(' ').filter(c => c) : 
        []) : 
      [];
    
    const dataAttrs = {};
    Array.from(element.attributes).forEach(attr => {
      if (attr.name.startsWith('data-')) {
        dataAttrs[attr.name] = attr.value;
      }
    });

    const ownText = (element.textContent || '').replace(/\\s+/g, ' ').trim();
    let textPreview = ownText.substring(0, 100);
    let selector = generateSelector(element);

    // What this element itself holds, so the preview can show the value the user
    // clicked rather than the first match of a selector that spans every row.
    const values = {
      text: ownText,
      href: element.getAttribute('href') || '',
      src: element.getAttribute('src') || element.getAttribute('data-src') || '',
      value: element.value != null ? String(element.value) : '',
      html: (element.innerHTML || '').trim().substring(0, 300)
    };
    let matchCount = 0, matchIndex = -1;
    try {
      const snap = document.evaluate(selector, document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
      matchCount = snap.snapshotLength;
      for (let i = 0; i < snap.snapshotLength; i++) {
        if (snap.snapshotItem(i) === element) { matchIndex = i; break; }
      }
    } catch (e) { /* selector not evaluable here */ }

    return {
      tag: element.tagName.toLowerCase(),
      id: element.id || '',
      classes: classes,
      data_attributes: dataAttrs,
      text_preview: textPreview,
      href: element.getAttribute('href') || '',
      values: values,
      match_count: matchCount,
      match_index: matchIndex,
      selector: selector,
      position: {
        top: rect.top,
        left: rect.left,
        width: rect.width,
        height: rect.height
      }
    };
  }

  function generateSelector(element) {
    // Generate stable XPath — same strategy as generateSelectorLocal in React layer
    function isStableClass(c) {
      if (!c || c.length < 2) return false;
      if (/[0-9]{5,}/.test(c)) return false;
      if (/[a-f0-9]{8,}/i.test(c)) return false;
      if (/^(jsx|css|sc|emotion|gen)-/i.test(c)) return false;
      return true;
    }
    function isSemanticClass(c) {
      return /price|title|name|rating|brand|result|product|item|card|offer|deal|desc|review|address|phone|contact|heading|star|location|category/i.test(c);
    }

    function getXPath(el) {
      if (!el || el.nodeType !== 1) return '';
      var tag = el.tagName.toLowerCase();

      // P1: Stable element ID
      if (el.id && isStableClass(el.id) && el.id.length > 2) {
        return '//*[@id="' + el.id + '"]';
      }

      // P2: Stable data attributes
      var stableAttrs = ['data-testid','data-test','data-component-type','itemprop','data-id'];
      for (var i=0;i<stableAttrs.length;i++) {
        var val = el.getAttribute(stableAttrs[i]);
        if (val && val.length < 60 && !/[0-9]{8,}/.test(val)) {
          return '//' + tag + '[@' + stableAttrs[i] + '="' + val + '"]';
        }
      }

      // P3: Semantic class on element
      if (el.className && typeof el.className === 'string') {
        var stableClasses = el.className.split(' ').filter(isStableClass);
        var semantic = null;
        for (var j=0;j<stableClasses.length;j++) {
          if (isSemanticClass(stableClasses[j])) { semantic = stableClasses[j]; break; }
        }
        if (semantic) return '//' + tag + '[contains(@class,"' + semantic + '")]';

        // P3b: Two stable classes for specificity
        if (stableClasses.length >= 2) {
          return '//' + tag + '[contains(@class,"' + stableClasses[0] + '") and contains(@class,"' + stableClasses[1] + '")]';
        }
        if (stableClasses.length === 1) {
          return '//' + tag + '[contains(@class,"' + stableClasses[0] + '")]';
        }
      }

      // P4: Nearest stable ancestor ID + short relative path
      var ancestor = el.parentElement;
      var d = 0;
      while (ancestor && d < 8 && ancestor.tagName !== 'HTML') {
        if (ancestor.id && isStableClass(ancestor.id)) {
          var path = [];
          var cur = el;
          while (cur && cur !== ancestor) {
            var t = cur.tagName.toLowerCase();
            var idx = 1;
            var sib = cur.previousElementSibling;
            while (sib) { if (sib.tagName.toLowerCase()===t) idx++; sib=sib.previousElementSibling; }
            path.unshift(t+'['+idx+']');
            cur = cur.parentElement;
          }
          return '//*[@id="'+ancestor.id+'"]/'+path.join('/');
        }
        ancestor = ancestor.parentElement; d++;
      }

      // P5: Parent stable class + position
      var parent = el.parentElement;
      if (parent && parent.className && typeof parent.className === 'string') {
        var pStable = parent.className.split(' ').filter(isStableClass);
        if (pStable.length > 0) {
          var idx2 = 1;
          var sib2 = el.previousElementSibling;
          while (sib2) { if (sib2.tagName.toLowerCase()===tag) idx2++; sib2=sib2.previousElementSibling; }
          return '//'+parent.tagName.toLowerCase()+'[contains(@class,"'+pStable[0]+'")]//'+tag+'['+idx2+']';
        }
      }

      // P6: Position fallback
      var fidx = 1;
      var fsib = el.previousElementSibling;
      while (fsib) { if (fsib.tagName.toLowerCase()===tag) fidx++; fsib=fsib.previousElementSibling; }
      return '//'+tag+'['+fidx+']';
    }

    var xpath = getXPath(element);
    return xpath || '//' + element.tagName.toLowerCase() + '[1]';
  }

  function updateHighlight(element) {
    if (!highlightOverlay || !element) return;

    const rect = element.getBoundingClientRect();
    const scrollTop = window.pageYOffset || document.documentElement.scrollTop;
    const scrollLeft = window.pageXOffset || document.documentElement.scrollLeft;

    highlightOverlay.style.top = (rect.top + scrollTop) + 'px';
    highlightOverlay.style.left = (rect.left + scrollLeft) + 'px';
    highlightOverlay.style.width = rect.width + 'px';
    highlightOverlay.style.height = rect.height + 'px';
    highlightOverlay.style.display = 'block';
  }

  function updateInfoBox(element) {
    if (!infoBox || !element) return;

    const info = getElementInfo(element);
    
    infoBox.innerHTML = \`
      <div style="margin-bottom: 8px; font-weight: 600; font-size: 14px;">
        👆 Click to Select
      </div>
      <div style="opacity: 0.95; font-size: 12px;">
        <strong>Tag:</strong> \${info.tag}<br/>
        \${info.classes.length > 0 ? \`<strong>Classes:</strong> \${info.classes.join(', ')}<br/>\` : ''}
        \${info.text_preview ? \`<strong>Text:</strong> "\${info.text_preview.substring(0, 60)}\${info.text_preview.length > 60 ? '...' : ''}"<br/>\` : ''}
        <strong>Selector:</strong> <code style="background: rgba(255,255,255,0.2); padding: 2px 6px; border-radius: 4px;">\${info.selector}</code>
      </div>
    \`;
    infoBox.style.display = 'block';
  }

  function handleMouseMove(e) {
    if (!isPickerEnabled) return;
    if (e.target === highlightOverlay || e.target === infoBox) return;
    
    hoveredElement = e.target;
    updateHighlight(e.target);
    updateInfoBox(e.target);
  }

  function handleClick(e) {
    // If picker is enabled, we select elements
    if (isPickerEnabled) {
      e.preventDefault();
      e.stopPropagation();
      if (e.stopImmediatePropagation) e.stopImmediatePropagation();

      const target = hoveredElement || e.target;
      if (!target || target === highlightOverlay || target === infoBox) {
        const x = e.clientX;
        const y = e.clientY;
        const elementsAtPoint = document.elementsFromPoint(x, y);
        const realTarget = elementsAtPoint.find(el => el !== highlightOverlay && el !== infoBox);
        if (realTarget) {
          processSelection(realTarget);
        }
        return;
      }

      processSelection(target);
      return;
    }

    // --- BROWSE MODE NAVIGATION ---
    const target = e.target;
    if (!target) return;

    // Helper to find navigation URL
    const getNavUrl = (el) => {
      let curr = el;
      let depth = 0;
      while (curr && curr !== document.body && depth < 10 && curr) {
        // Check for rewritten links first (highest priority)
        if (curr.getAttribute('data-original-href')) return curr.getAttribute('data-original-href');
        if (curr.getAttribute('data-original-action')) return curr.getAttribute('data-original-action');
        
        // Standard checks
        if (curr.tagName === 'A' && curr.href && !curr.href.startsWith('javascript:')) return curr.href;
        if (curr.getAttribute('data-href')) return curr.getAttribute('data-href');
        if (curr.getAttribute('data-url')) return curr.getAttribute('data-url');
        if (curr.getAttribute('data-link')) return curr.getAttribute('data-link');
        if (curr.getAttribute('data-action')) return curr.getAttribute('data-action');
        
        // Better onclick detection
        if (curr.getAttribute('onclick')) {
          const js = curr.getAttribute('onclick');
          // Catch location=, location.href=, window.location= with various quote styles
          let match = js.match(/(?:window\\.|document\\.)?location(?:\\.href)?\\s*=\\s*(['"])(.*?)\\1/);
          if (match) return match[2];
          
          // Catch location.assign(), location.replace()
          match = js.match(/(?:window\\.|document\\.)?location\\.(?:assign|replace)\\(\\s*(['"])(.*?)\\1\\s*\\)/);
          if (match) return match[2];

          // Catch window.open()
          match = js.match(/window\\.open\\(\\s*(['"])(.*?)\\1/);
          if (match) return match[2];
        }

        // Handle form parent
        if (curr.tagName === 'FORM' && curr.action) return curr.action;
        
        curr = curr.parentElement;
        depth++;
      }
      return null;
    };

    const foundUrl = getNavUrl(target);

    if (foundUrl && !foundUrl.startsWith('javascript:') && !foundUrl.startsWith('#')) {
      e.preventDefault();
      e.stopPropagation();
      if (e.stopImmediatePropagation) e.stopImmediatePropagation();
      
      // Get selector for recording
      const getSelector = (el) => {
        if (el.id) return \`#\${el.id}\`;
        if (el.className) {
          const classes = el.className.split(' ').filter(c => c).join('.');
          if (classes) return \`\${el.tagName.toLowerCase()}.\${classes}\`;
        }
        return el.tagName.toLowerCase();
      };
      
      const selector = getSelector(target);
      const elementText = target.textContent?.trim().substring(0, 100) || null;
      
      // Stop browser navigation immediately
      window.stop();

      // Resolve relative URL
      let absoluteUrl = foundUrl;
      try {
        absoluteUrl = new URL(foundUrl, document.baseURI).href;
      } catch (err) {}

      console.log('🔗 Intercepting navigation attempt to:', absoluteUrl);
      
      // NOTE: this code runs inside the iframe, so it has no access to React
      // state or navigationRecorder. It used to call them here, which threw
      // "historyIndex is not defined" and killed the handler before the
      // postMessage below ever ran. The parent records the click when it
      // receives the NAVIGATION message.
      // Record the clicked element's container so backend gets ground-truth container info
      // (avoids guessing from 800+ elements on the page)
      const getContainerSel = (el) => {
        let curr = el.parentElement;
        let d = 0;
        while (curr && curr !== document.body && d < 6) {
          const tag = curr.tagName.toLowerCase();
          const cls = curr.className && typeof curr.className === 'string'
            ? curr.className.split(' ').filter(c => c && c.length > 2 && !/^(jsx-|css-|sc-)/i.test(c))[0]
            : null;
          if (cls) return tag + '.' + cls;
          curr = curr.parentElement; d++;
        }
        return null;
      };
      const containerSel = getContainerSel(target);

      window.parent.postMessage({
        type: 'NAVIGATION',
        url: absoluteUrl,
        clickedSelector: selector,
        containerSelector: containerSel,
        elementText: elementText
      }, '*');
      return;
    }

    // Polling Watcher for Iframe Location (Last Resort for JS-only redirects)
    if (!window.__nav_watcher_active__) {
      window.__nav_watcher_active__ = true;
      let lastUrl = window.location.href;
      setInterval(() => {
        try {
          const currentUrl = window.location.href;
          if (currentUrl !== lastUrl && !currentUrl.startsWith('about:') && !currentUrl.startsWith('data:')) {
            console.warn("🚨 Emergency Navigation Watcher caught change:", currentUrl);
            lastUrl = currentUrl;
            window.stop();
            window.parent.postMessage({ type: 'NAVIGATION', url: currentUrl }, '*');
          }
        } catch(e) {
          // Cross-origin error means it actually DID navigate away!
          console.error("🚨 Cross-origin navigation detected via error!");
          // Since we can't see the URL, we might want to refresh the current page or notify parent.
        }
      }, 200);
    }
  }

  // Also catch mousedown/mouseup to beat sites that navigate on those events
  document.addEventListener('mousedown', (e) => {
     // Triggering our click handler on mousedown handles sites that navigate early
     handleClick(e);
  }, true);
  document.addEventListener('mouseup', handleClick, true);

  function processSelection(element) {
    const elementInfo = getElementInfo(element);
    console.log('✨ Sending selection to parent:', elementInfo);
    
    window.parent.postMessage({
      type: 'ELEMENT_CLICKED',
      selector: elementInfo.selector,
      elementInfo: elementInfo
    }, '*');
  }

  function togglePicker(enabled) {
    isPickerEnabled = enabled;
    window.__PICKER_ACTIVE__ = enabled;

    if (enabled) {
      createHighlightOverlay();
      createInfoBox();
      document.body.style.cursor = 'crosshair';
    } else {
      document.body.style.cursor = 'default';
      
      if (highlightOverlay) {
        highlightOverlay.remove();
        highlightOverlay = null; // Clear reference to force recreation
      }
      if (infoBox) {
        infoBox.remove();
        infoBox = null; // Clear reference
      }
      hoveredElement = null;
    }
  }

  // Intercept JS Navigation Methods
  try {
    const notifyNav = (url) => {
      console.log("🛡️ Trapped JS navigation:", url);
      let absoluteUrl = url;
      try {
        absoluteUrl = new URL(url, document.baseURI).href;
      } catch (err) {}
      
      // Stop checking, we have a URL!
      window.stop();
      window.parent.postMessage({ type: 'NAVIGATION', url: absoluteUrl }, '*');
    };

    // Trap location.assign/replace
    // Note: These might be read-only but often writable in some contexts or if patched early enough
    window.location.assign = notifyNav;
    window.location.replace = notifyNav;
    
    // Trap History API (SPA navigation)
    const originalPushState = window.history.pushState;
    window.history.pushState = function(state, unused, url) {
        if (url) notifyNav(url);
        return originalPushState.apply(this, arguments);
    };
    const originalReplaceState = window.history.replaceState;
    window.history.replaceState = function(state, unused, url) {
        if (url) notifyNav(url);
        return originalReplaceState.apply(this, arguments);
    };
    
    // Also trap window.open
    const originalOpen = window.open;
    window.open = function(url) {
      if (url) notifyNav(url);
      return null; // Block popup
    };

  } catch (e) {
    console.warn("⚠️ Could not trap navigation methods:", e);
  }

  function handleSubmit(e) {
    if (isPickerEnabled) return;
    
    e.preventDefault();
    e.stopPropagation();
    
    const form = e.target;
    let url = form.action;
    
    if (url) {
      // Add query params for GET forms
      if (form.method.toLowerCase() === 'get') {
        const formData = new FormData(form);
        const params = new URLSearchParams();
        for (const [key, value] of formData.entries()) {
          params.append(key, value);
        }
        url = url.includes('?') ? \`\${url}&\${params.toString()}\` : \`\${url}?\${params.toString()}\`;
      }
      
      let absoluteUrl = url;
      try {
        absoluteUrl = new URL(url, document.baseURI).href;
      } catch (err) {}
      
      console.log('📝 Intercepting form submission:', absoluteUrl);
      window.parent.postMessage({
        type: 'NAVIGATION',
        url: absoluteUrl
      }, '*');
    }
  }

  // Global listeners - USE CAPTURE PHASE to win against page scripts
  document.addEventListener('mousemove', handleMouseMove, true);
  document.addEventListener('click', handleClick, true);
  document.addEventListener('submit', handleSubmit, true);
  
  // Also block some other navigation events
  window.onbeforeunload = function() {
    console.log("Blocking breakout attempt!");
    // return "Navigation is proxied. Please wait."; // Removing string to avoid annoying native prompt
  };

  window.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'TOGGLE_PICKER') {
      togglePicker(event.data.enabled !== undefined ? event.data.enabled : !isPickerEnabled);
    }
  });

  window.parent.postMessage({ type: 'PICKER_READY' }, '*');
  console.log('🚀 Element picker script is live');
})();
`;
