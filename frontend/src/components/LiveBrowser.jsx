import React, { useEffect, useRef, useState, useCallback } from "react";
import "./LiveBrowser.css";

const API_BASE = process.env.REACT_APP_API_BASE || "http://localhost:8001/api";
const WS_BASE = API_BASE.replace(/^http/, "ws");

/**
 * A real browser page, streamed.
 *
 * The backend keeps a live Playwright page and sends JPEG frames; every mouse
 * move, click, scroll and keystroke here is forwarded to that page. Links,
 * search boxes, dropdowns, logins and SPA routing therefore behave exactly as
 * they do in a normal browser — unlike the old HTML-snapshot iframe, where the
 * site's own JavaScript had nothing real to talk to.
 *
 * In selection mode input is not forwarded: hovering asks the page which
 * element is under the cursor and clicking hands it to the picker.
 */
export default function LiveBrowser({
  url,
  useUserChrome,
  storageState,
  selectionEnabled,
  depth = 0,
  onElementPicked,
  onUrlChange,
  onStatus,
}) {
  const wrapperRef = useRef(null);
  const imgRef = useRef(null);
  const socketRef = useRef(null);
  const frameSizeRef = useRef({ width: 1280, height: 800 });
  const hoverTimerRef = useRef(0);

  const [frameSrc, setFrameSrc] = useState(null);
  const [connected, setConnected] = useState(false);
  const [currentUrl, setCurrentUrl] = useState(url);
  const [addressValue, setAddressValue] = useState(url);
  const [hover, setHover] = useState(null);
  const [realChrome, setRealChrome] = useState(false);
  const [parentLevels, setParentLevels] = useState(0);
  const [error, setError] = useState(null);

  // Keep the newest values available inside the socket callbacks without
  // tearing the connection down on every render.
  const selectionRef = useRef(selectionEnabled);
  const parentRef = useRef(parentLevels);
  useEffect(() => { selectionRef.current = selectionEnabled; }, [selectionEnabled]);
  useEffect(() => { parentRef.current = parentLevels; }, [parentLevels]);

  const send = useCallback((msg) => {
    const sock = socketRef.current;
    if (sock && sock.readyState === WebSocket.OPEN) sock.send(JSON.stringify(msg));
  }, []);

  // Map a click in the displayed image onto page coordinates
  const toPageCoords = useCallback((e) => {
    const img = imgRef.current;
    if (!img) return { x: 0, y: 0 };
    const rect = img.getBoundingClientRect();
    const { width, height } = frameSizeRef.current;
    return {
      x: Math.round(((e.clientX - rect.left) / rect.width) * width),
      y: Math.round(((e.clientY - rect.top) / rect.height) * height),
    };
  }, []);

  // Connect once per url / browser choice
  useEffect(() => {
    if (!url) return;
    let closed = false;

    const box = wrapperRef.current?.getBoundingClientRect();
    const params = new URLSearchParams({
      url,
      use_user_chrome: String(!!useUserChrome),
      width: String(Math.round(box?.width || 1280)),
      height: String(Math.round(box?.height || 800)),
    });
    // The saved session is NOT sent here: it is a large cookie jar and would
    // blow the handshake URL past the server's request-line limit. The backend
    // looks it up by hostname instead.

    onStatus?.({ loading: true });
    setError(null);
    const socket = new WebSocket(`${WS_BASE}/live?${params.toString()}`);
    socketRef.current = socket;
    console.log("[live] opening socket", { url, useUserChrome });
    socket.onopen = () => console.log("[live] socket open");

    socket.onmessage = (event) => {
      if (closed) return;   // a superseded session must not touch the UI
      const msg = JSON.parse(event.data);

      if (msg.type === "frame") {
        const meta = msg.metadata || {};
        if (meta.deviceWidth) {
          frameSizeRef.current = { width: meta.deviceWidth, height: meta.deviceHeight };
        }
        setFrameSrc(`data:image/jpeg;base64,${msg.data}`);
      } else if (msg.type === "ready") {
        setConnected(true);
        setCurrentUrl(msg.url);
        setAddressValue(msg.url);
        setRealChrome(!!msg.attached);
        onStatus?.({ loading: false, attached: msg.attached, attachFailed: msg.attach_failed });
      } else if (msg.type === "url") {
        setCurrentUrl(msg.url);
        setAddressValue(msg.url);
        onUrlChange?.(msg.url);
      } else if (msg.type === "hover") {
        setHover(msg.element);
      } else if (msg.type === "picked") {
        setHover(null);
        if (msg.element) onElementPicked?.(msg.element, msg.url);
      } else if (msg.type === "notice") {
        // Non-fatal: the site did something worth explaining (empty page, data
        // blocked) but the session is still usable.
        onStatus?.({ loading: false, notice: msg.message });
      } else if (msg.type === "error") {
        setError(msg.message);
        onStatus?.({ loading: false, error: msg.message });
      }
    };

    socket.onerror = () => {
      if (!closed) setError("Lost the connection to the live browser.");
    };
    socket.onclose = (ev) => {
      console.log("[live] socket closed", { code: ev.code, reason: ev.reason, byUs: closed });
      if (!closed) setConnected(false);
    };

    return () => {
      closed = true;
      socket.close();
      socketRef.current = null;
    };
    // Intentionally keyed only on the session inputs: re-running on every
    // callback identity change would tear down the live browser mid-browse.
  }, [url, useUserChrome, storageState]);

  // Keep the remote viewport the same size as the view showing it, so the page
  // fills the frame instead of being letterboxed and lays itself out for the
  // width the user actually sees.
  useEffect(() => {
    const stage = wrapperRef.current;
    if (!stage || typeof ResizeObserver === "undefined") return;
    let last = { w: 0, h: 0 };
    const report = () => {
      const rect = stage.getBoundingClientRect();
      const w = Math.round(rect.width);
      const h = Math.round(rect.height);
      if (!w || !h) return;
      if (Math.abs(w - last.w) < 8 && Math.abs(h - last.h) < 8) return;
      last = { w, h };
      send({ type: "resize", width: w, height: h });
    };
    const observer = new ResizeObserver(report);
    observer.observe(stage);
    const timer = setTimeout(report, 800);   // once the socket is up
    return () => { observer.disconnect(); clearTimeout(timer); };
  }, [send, connected]);

  // ---- input forwarding ---------------------------------------------------

  const handleMouseMove = (e) => {
    const { x, y } = toPageCoords(e);
    if (selectionRef.current) {
      // Throttle: the round trip queries the live DOM
      const now = Date.now();
      if (now - hoverTimerRef.current < 60) return;
      hoverTimerRef.current = now;
      send({ type: "hover_info", x, y, up: parentRef.current });
    } else {
      send({ type: "mousemove", x, y });
    }
  };

  const handleClick = (e) => {
    e.preventDefault();
    const { x, y } = toPageCoords(e);
    if (selectionRef.current) {
      send({ type: "pick", x, y, up: parentRef.current });
    } else {
      send({ type: "click", x, y, clickCount: e.detail || 1 });
      wrapperRef.current?.focus();
    }
  };

  // React registers onWheel passively, so it cannot stop the page behind the
  // view from scrolling too. Bind it natively instead: scrolling here must move
  // the remote page only, exactly as it would in a browser tab.
  useEffect(() => {
    const stage = wrapperRef.current;
    if (!stage) return;
    const onWheel = (e) => {
      e.preventDefault();
      const { x, y } = toPageCoords(e);
      send({ type: "wheel", x, y, deltaX: e.deltaX, deltaY: e.deltaY });
      if (selectionRef.current) setHover(null);
    };
    stage.addEventListener("wheel", onWheel, { passive: false });
    return () => stage.removeEventListener("wheel", onWheel);
  }, [send, toPageCoords]);

  const handleKeyDown = (e) => {
    if (selectionRef.current) return;
    // Printable characters go through insert_text so IME/layout stays correct
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      send({ type: "text", text: e.key });
    } else {
      const named = {
        Backspace: "Backspace", Enter: "Enter", Tab: "Tab", Escape: "Escape",
        ArrowUp: "ArrowUp", ArrowDown: "ArrowDown", ArrowLeft: "ArrowLeft",
        ArrowRight: "ArrowRight", Delete: "Delete", Home: "Home", End: "End",
        PageUp: "PageUp", PageDown: "PageDown",
      };
      if (named[e.key]) send({ type: "key", key: named[e.key] });
      else if (e.ctrlKey && e.key.length === 1) send({ type: "key", key: `Control+${e.key}` });
    }
    e.preventDefault();
  };

  const go = (e) => {
    e?.preventDefault();
    if (addressValue) send({ type: "navigate", url: addressValue });
  };

  // Highlight box, mapped back from page coords to displayed pixels
  const highlightStyle = (() => {
    if (!hover?.position || !imgRef.current) return null;
    const rect = imgRef.current.getBoundingClientRect();
    const { width, height } = frameSizeRef.current;
    const scaleX = rect.width / width;
    const scaleY = rect.height / height;
    return {
      top: hover.position.top * scaleY,
      left: hover.position.left * scaleX,
      width: hover.position.width * scaleX,
      height: hover.position.height * scaleY,
    };
  })();

  return (
    <div className="live-browser">
      <div className="live-toolbar">
        <button onClick={() => send({ type: "back" })} title="Back">◀</button>
        <button onClick={() => send({ type: "forward" })} title="Forward">▶</button>
        <button onClick={() => send({ type: "reload" })} title="Reload">⟳</button>
        <form className="live-address" onSubmit={go}>
          <input
            value={addressValue}
            onChange={(e) => setAddressValue(e.target.value)}
            spellCheck="false"
            aria-label="Address"
          />
          <button type="submit">Go</button>
        </form>
        {depth > 0 && (
          <span className="live-depth" title="Fields picked here are treated as detail-page fields">
            Depth {depth}
          </span>
        )}
        <span className={`live-status ${connected ? "on" : "off"}`}
              title={realChrome ? "Running in a real Chrome profile" : "Running in the built-in browser"}>
          {error ? "error" : connected ? (realChrome ? "live · Chrome" : "live") : "connecting…"}
        </span>
        {selectionEnabled && (
          <label className="live-parent">
            Widen selection
            <input
              type="range" min="0" max="6" value={parentLevels}
              onChange={(e) => setParentLevels(Number(e.target.value))}
            />
            <span>{parentLevels}</span>
          </label>
        )}
      </div>

      <div
        className={`live-stage ${selectionEnabled ? "selecting" : ""}`}
        ref={wrapperRef}
        tabIndex={0}
        onMouseMove={handleMouseMove}
        onClick={handleClick}
        onKeyDown={handleKeyDown}
        onMouseLeave={() => setHover(null)}
      >
        {frameSrc ? (
          <img ref={imgRef} src={frameSrc} alt="live page" draggable={false} />
        ) : (
          <div className="live-placeholder">
            {error ? `⚠️ ${error}` : "Starting a real browser…"}
          </div>
        )}

        {selectionEnabled && highlightStyle && (
          <div className="live-highlight" style={highlightStyle}>
            {hover && (
              <div className="live-highlight-label">
                {hover.tag}
                {hover.classes?.length ? `.${hover.classes[0]}` : ""}
                {hover.text_preview ? ` — "${hover.text_preview.slice(0, 40)}"` : ""}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="live-hint">
        {selectionEnabled
          ? "Selection mode — hover to highlight, click to pick. Drag the slider to select the surrounding card."
          : "Browse mode — this is a real browser: click links, search, log in, scroll. Then hit Enable Selection."}
        <span className="live-url" title={currentUrl}>{currentUrl}</span>
      </div>
    </div>
  );
}
