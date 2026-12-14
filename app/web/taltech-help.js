/*
 * TalTech help button for the PiKVM page.
 *
 * Collects, inside the page the user is working in:
 *   - errors (console.error / console.warn, page errors, failed requests),
 *   - WebSocket and WebRTC disconnects,
 *   - video numbers every few seconds (fps, kbps, packet loss).
 * Never anything that is shown on the phone screen: no images, no text from the stream.
 * IP addresses and URL parameters are masked before anything is kept.
 *
 * When the user clicks "עזרה", the assistant opens in a small window and gets
 * the last 10 minutes of these events, so it can tell what is wrong.
 *
 * Add to the page (as early as possible, so it sees the page's own connections):
 *   <script src="taltech-help.js" data-assistant="http://ASSISTANT-SERVER:8000/"
 *           data-cell="4" data-place="#toolbar-selector"></script>
 *   data-assistant  the assistant's address (required)
 *   data-cell       the cell number, if known (or ?cell=4 in the page address)
 *   data-place      where to put the button; without it the button floats at the corner
 * Your own button can call TalTechHelp.open() instead.
 */
(function () {
  var me = document.currentScript || {};
  var opt = me.dataset || {};
  var ASSISTANT = opt.assistant || "http://localhost:8000/";
  var KEEP_MS = 10 * 60 * 1000, MAX_EVENTS = 40;
  var events = [], video = null;

  function mask(s) {
    return String(s)
      .replace(/\b\d{1,3}(?:\.\d{1,3}){3}\b/g, "<ip>")
      .replace(/([?&][^=&\s#]+=)[^&\s#]+/g, "$1…")
      .slice(0, 300);
  }
  function note(kind, text) {
    events.push({ t: Date.now(), kind: kind, msg: mask(text) });
    if (events.length > MAX_EVENTS) events.shift();
  }
  function str(a) {
    if (a && a.message) return a.message;
    if (typeof a === "object") { try { return JSON.stringify(a); } catch (e) { return String(a); } }
    return String(a);
  }

  // --- console and page errors
  ["error", "warn"].forEach(function (level) {
    var orig = console[level];
    console[level] = function () {
      try { note("console." + level, Array.prototype.map.call(arguments, str).join(" ")); } catch (e) {}
      return orig.apply(console, arguments);
    };
  });
  window.addEventListener("error", function (e) {
    if (e.target && e.target !== window && (e.target.src || e.target.href)) {
      note("load", "failed to load " + (e.target.src || e.target.href));
    } else {
      note("error", e.message || "page error");
    }
  }, true);
  window.addEventListener("unhandledrejection", function (e) { note("promise", str(e.reason)); });

  // --- requests
  if (window.fetch) {
    var origFetch = window.fetch;
    window.fetch = function (input) {
      var url = (input && input.url) || input;
      return origFetch.apply(this, arguments).then(function (r) {
        if (r.status >= 400) note("http", "HTTP " + r.status + " " + url);
        return r;
      }, function (err) {
        note("http", "request failed " + url + " " + str(err));
        throw err;
      });
    };
  }
  var xOpen = XMLHttpRequest.prototype.open, xSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u) { this._tt = u; return xOpen.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function () {
    var x = this;
    x.addEventListener("loadend", function () {
      if (x.status === 0 || x.status >= 400) note("http", "HTTP " + x.status + " " + x._tt);
    });
    return xSend.apply(this, arguments);
  };

  // --- WebSocket (the PiKVM page keeps one open for keyboard, mouse and status)
  if (window.WebSocket) {
    var WS = window.WebSocket;
    var Wrapped = function (url, protocols) {
      var ws = protocols === undefined ? new WS(url) : new WS(url, protocols);
      ws.addEventListener("close", function (ev) {
        if (ev.code !== 1000) note("websocket", "WebSocket closed code=" + ev.code);
      });
      ws.addEventListener("error", function () { note("websocket", "WebSocket error"); });
      return ws;
    };
    Wrapped.prototype = WS.prototype;
    ["CONNECTING", "OPEN", "CLOSING", "CLOSED"].forEach(function (k) { Wrapped[k] = WS[k]; });
    window.WebSocket = Wrapped;
  }

  // --- WebRTC video: numbers only, every 3 seconds
  if (window.RTCPeerConnection) {
    var PC = window.RTCPeerConnection;
    var WrappedPC = function (cfg, extra) {
      var pc = new PC(cfg, extra);
      watch(pc);
      return pc;
    };
    WrappedPC.prototype = PC.prototype;
    if (PC.generateCertificate) WrappedPC.generateCertificate = PC.generateCertificate.bind(PC);
    window.RTCPeerConnection = WrappedPC;
  }
  function watch(pc) {
    var last = null;
    pc.addEventListener("connectionstatechange", function () {
      if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
        note("webrtc", "WebRTC connection " + pc.connectionState);
      }
    });
    var timer = setInterval(function () {
      if (pc.connectionState === "closed") { clearInterval(timer); return; }
      pc.getStats().then(function (report) {
        report.forEach(function (s) {
          if (s.type !== "inbound-rtp" || s.kind !== "video") return;
          if (last) {
            var dt = (s.timestamp - last.timestamp) / 1000 || 1;
            var lost = (s.packetsLost || 0) - (last.packetsLost || 0);
            var got = (s.packetsReceived || 0) - (last.packetsReceived || 0);
            video = {
              fps: s.framesPerSecond != null ? Math.round(s.framesPerSecond)
                                             : Math.round(((s.framesDecoded || 0) - (last.framesDecoded || 0)) / dt),
              kbps: Math.round(((s.bytesReceived || 0) - (last.bytesReceived || 0)) * 8 / dt / 1000),
              loss_pct: got + lost > 0 ? Math.round(100 * lost / (got + lost)) : 0,
              at: Date.now()
            };
          }
          last = s;
        });
      }).catch(function () {});
    }, 3000);
  }

  // --- the stream line PiKVM writes above the video, e.g. "WebRTC H.264 - 1920x1080 / 952 kbps / 30 dyn.fps".
  // Works in every video mode (MJPEG has no WebRTC numbers), and tells "no signal" / "offline" apart.
  var lastState = "";
  function readStreamLine() {
    var el = document.querySelector("#stream-window .window-grab, #stream-window1 .window-grab, #stream-window-header .window-grab");
    var text = el ? (el.textContent || "").toLowerCase().trim() : "";
    var state = text.indexOf("no signal") >= 0 ? "stream: no signal"
              : text.indexOf("offline") >= 0 ? "stream: offline" : "";
    if (state && state !== lastState) note("stream", state);
    lastState = state;
    // PiKVM's own "no activity" popup (customized page) means no picture for a while
    var pop = document.getElementById("inactivity-modal-overlay");
    var shown = !!(pop && pop.style.display !== "none");
    if (shown && !readStreamLine.popup) note("page", "inactivity popup shown");
    readStreamLine.popup = shown;
    if (video && Date.now() - video.at < 6000 && !video.fromLine) return;  // WebRTC numbers are better
    var fps = text.match(/(\d+(?:\.\d+)?)\s*(?:dyn\.?\s*)?fps/);
    var kbps = text.match(/(\d+)\s*kbps/);
    if (state) {
      video = { fps: 0, kbps: 0, loss_pct: 0, at: Date.now(), fromLine: true };
    } else if (fps) {
      video = { fps: Math.round(parseFloat(fps[1])), kbps: kbps ? parseInt(kbps[1], 10) : 9999,
                loss_pct: 0, at: Date.now(), fromLine: true };
    }
  }
  setInterval(function () { try { readStreamLine(); } catch (e) {} }, 3000);

  // --- what goes to the assistant
  function context() {
    var now = Date.now();
    var cell = opt.cell || new URLSearchParams(location.search).get("cell") || "";
    return {
      v: 1,
      page: "pikvm",
      cell: String(cell).slice(0, 20),
      events: events.filter(function (e) { return now - e.t < KEEP_MS; })
                    .map(function (e) { return { ago_s: Math.round((now - e.t) / 1000), kind: e.kind, msg: e.msg }; }),
      video: video && now - video.at < 15000 ? { fps: video.fps, kbps: video.kbps, loss_pct: video.loss_pct } : null
    };
  }
  function open() {
    var json = JSON.stringify(context());
    var b64 = btoa(unescape(encodeURIComponent(json)));
    // A new window, not a frame: the PiKVM page is https and the assistant may be http.
    // The data travels after '#', so it is never written to any server log.
    window.open(ASSISTANT + "#ctx=" + encodeURIComponent(b64), "taltech-help",
                "width=460,height=760,resizable=yes,scrollbars=yes");
  }

  function addButton() {
    var b = document.createElement("button");
    b.type = "button";
    b.textContent = "עזרה ?";
    b.title = "עוזר טל-טק";
    b.addEventListener("click", open);
    var place = opt.place && document.querySelector(opt.place);
    if (place && place.tagName === "UL") {
      // PiKVM navbar: same look as the other custom buttons there
      var li = document.createElement("li");
      li.className = "right";
      b.className = "menu-item";
      b.style.cssText = "background-color:#1f3864;font-weight:bold;color:white;padding:0px 15px;border:none;cursor:pointer;";
      li.appendChild(b);
      place.appendChild(li);
    } else if (place) {
      place.appendChild(b);
    } else {
      b.style.cssText = "position:fixed;bottom:16px;left:16px;z-index:99999;padding:10px 16px;" +
        "border:0;border-radius:20px;background:#1f3864;color:#fff;font:bold 15px Arial,sans-serif;" +
        "box-shadow:0 2px 8px rgba(0,0,0,.35);cursor:pointer";
      document.body.appendChild(b);
    }
  }
  if (opt.button !== "none") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", addButton);
    else addButton();
  }

  window.TalTechHelp = {
    open: open,
    context: context,
    // for the demo page only: pretend the video looks like this
    _setVideo: function (v) { video = { fps: v.fps, kbps: v.kbps, loss_pct: v.loss_pct || 0, at: Date.now() }; },
    _readNow: function () { readStreamLine(); }
  };
})();
