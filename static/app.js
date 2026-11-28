(() => {
  const powerBtn = document.getElementById("powerBtn");
  const powerIcon = document.getElementById("powerIcon");
  const powerLabel = document.getElementById("powerLabel");
  const statusPill = document.getElementById("statusPill");
  const statusText = document.getElementById("statusText");
  const vizCanvas = document.getElementById("vizCanvas");
  const vizCtx = vizCanvas.getContext("2d");
  const volSlider = document.getElementById("volSlider");
  const volText = document.getElementById("volText");
  const panSlider = document.getElementById("panSlider");
  const panText = document.getElementById("panText");
  const eqGroup = document.getElementById("eqGroup");
  const latencyGroup = document.getElementById("latencyGroup");
  const statRate = document.getElementById("statRate");
  const statBuf = document.getElementById("statBuf");
  const statPing = document.getElementById("statPing");

  let ws = null;
  let audioCtx = null;
  let gainNode = null;
  let panNode = null;
  let lowFilter = null;
  let midFilter = null;
  let highFilter = null;
  let compressor = null;
  let analyser = null;
  let freqData = null;

  let isPlaying = false;
  let sampleRate = 48000;
  let channels = 2;
  let targetBufferSec = 0.095;
  let nextPlayTime = 0;
  let wakeLock = null;
  let pingTimer = null;
  let reconnectTimer = null;
  let userStopped = true;
  let currentEq = "flat";

  const EQ_PRESETS = {
    flat:   { low: 0,  mid: 0,  high: 0 },
    bass:   { low: 7,  mid: -1, high: 2 },
    voice:  { low: -3, mid: 5,  high: 3 },
    cinema: { low: 5,  mid: -2, high: 4 },
  };

  function setStatus(text, connected) {
    statusText.textContent = text;
    statusPill.classList.toggle("connected", Boolean(connected));
  }

  function applyEq(presetName) {
    currentEq = presetName;
    const p = EQ_PRESETS[presetName] || EQ_PRESETS.flat;
    if (audioCtx && lowFilter && midFilter && highFilter) {
      const now = audioCtx.currentTime;
      lowFilter.gain.setTargetAtTime(p.low, now, 0.03);
      midFilter.gain.setTargetAtTime(p.mid, now, 0.03);
      highFilter.gain.setTargetAtTime(p.high, now, 0.03);
    }
  }

  function updateVolume() {
    const val = Number(volSlider.value);
    volText.textContent = `${val}%`;
    if (gainNode && audioCtx) {
      gainNode.gain.setTargetAtTime(val / 100, audioCtx.currentTime, 0.015);
    }
  }

  function updatePan() {
    const val = Number(panSlider.value);
    if (val === 0) panText.textContent = "وسط";
    else if (val < 0) panText.textContent = `چپ ${Math.abs(val)}%`;
    else panText.textContent = `راست ${val}%`;
    if (panNode && audioCtx) {
      panNode.pan.setTargetAtTime(val / 100, audioCtx.currentTime, 0.02);
    }
  }

  volSlider.addEventListener("input", updateVolume);
  panSlider.addEventListener("input", updatePan);

  eqGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".eq-btn");
    if (!btn) return;
    eqGroup.querySelectorAll(".eq-btn").forEach((b) => b.classList.remove("selected"));
    btn.classList.add("selected");
    applyEq(btn.dataset.eq);
  });

  latencyGroup.addEventListener("click", (e) => {
    const btn = e.target.closest(".mode-btn");
    if (!btn) return;
    latencyGroup.querySelectorAll(".mode-btn").forEach((b) => b.classList.remove("selected"));
    btn.classList.add("selected");
    targetBufferSec = Number(btn.dataset.ms) / 1000;
    if (audioCtx) {
      nextPlayTime = audioCtx.currentTime + targetBufferSec;
    }
  });

  async function requestWakeLock() {
    if ("wakeLock" in navigator) {
      try {
        wakeLock = await navigator.wakeLock.request("screen");
      } catch (_) {}
    }
  }

  function releaseWakeLock() {
    if (wakeLock) {
      try { wakeLock.release(); } catch (_) {}
      wakeLock = null;
    }
  }

  function initAudioContext() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!audioCtx) {
      audioCtx = new Ctx({ latencyHint: "interactive" });

      lowFilter = audioCtx.createBiquadFilter();
      lowFilter.type = "lowshelf";
      lowFilter.frequency.value = 140;

      midFilter = audioCtx.createBiquadFilter();
      midFilter.type = "peaking";
      midFilter.frequency.value = 1400;
      midFilter.Q.value = 1.0;

      highFilter = audioCtx.createBiquadFilter();
      highFilter.type = "highshelf";
      highFilter.frequency.value = 4500;

      gainNode = audioCtx.createGain();

      compressor = audioCtx.createDynamicsCompressor();
      compressor.threshold.value = -10;
      compressor.knee.value = 12;
      compressor.ratio.value = 6;

      panNode = audioCtx.createStereoPanner ? audioCtx.createStereoPanner() : null;

      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 64;
      freqData = new Uint8Array(analyser.frequencyBinCount);

      // Chain: source -> low -> mid -> high -> gain -> compressor -> (pan) -> analyser -> destination
      lowFilter.connect(midFilter);
      midFilter.connect(highFilter);
      highFilter.connect(gainNode);
      gainNode.connect(compressor);
      if (panNode) {
        compressor.connect(panNode);
        panNode.connect(analyser);
      } else {
        compressor.connect(analyser);
      }
      analyser.connect(audioCtx.destination);

      applyEq(currentEq);
      updateVolume();
      updatePan();
    }
    if (audioCtx.state === "suspended") {
      audioCtx.resume();
    }
    nextPlayTime = audioCtx.currentTime + targetBufferSec;
  }

  function drawVisualizer() {
    const w = vizCanvas.width;
    const h = vizCanvas.height;
    vizCtx.clearRect(0, 0, w, h);

    if (isPlaying && analyser && freqData) {
      analyser.getByteFrequencyData(freqData);
      const bars = 28;
      const gap = 3;
      const barW = (w - gap * (bars - 1)) / bars;
      for (let i = 0; i < bars; i++) {
        const val = freqData[i] / 255;
        const barH = Math.max(3, val * (h - 8));
        const x = i * (barW + gap);
        const y = (h - barH) / 2;
        const grad = vizCtx.createLinearGradient(0, y, 0, y + barH);
        grad.addColorStop(0, "#38bdf8");
        grad.addColorStop(1, "#a855f7");
        vizCtx.fillStyle = grad;
        vizCtx.beginPath();
        vizCtx.roundRect(x, y, barW, barH, 3);
        vizCtx.fill();
      }
    } else {
      vizCtx.fillStyle = "rgba(148, 163, 184, 0.25)";
      vizCtx.fillRect(16, h / 2 - 1, w - 32, 2);
    }
    requestAnimationFrame(drawVisualizer);
  }
  requestAnimationFrame(drawVisualizer);

  function playPcmChunk(arrayBuffer) {
    if (!audioCtx || !lowFilter || !isPlaying) return;
    if (audioCtx.state === "suspended") {
      audioCtx.resume();
    }

    const int16 = new Int16Array(arrayBuffer);
    const frameCount = Math.floor(int16.length / channels);
    if (frameCount <= 0) return;

    const audioBuffer = audioCtx.createBuffer(channels, frameCount, sampleRate);
    if (channels === 1) {
      const ch0 = audioBuffer.getChannelData(0);
      for (let i = 0; i < frameCount; i++) {
        ch0[i] = int16[i] / 32768;
      }
    } else {
      const ch0 = audioBuffer.getChannelData(0);
      const ch1 = audioBuffer.getChannelData(1);
      for (let i = 0; i < frameCount; i++) {
        ch0[i] = int16[i * 2] / 32768;
        ch1[i] = int16[i * 2 + 1] / 32768;
      }
    }

    const now = audioCtx.currentTime;
    if (nextPlayTime < now - 0.01) {
      nextPlayTime = now + targetBufferSec;
    }
    if (nextPlayTime - now > targetBufferSec + 0.11) {
      nextPlayTime = now + targetBufferSec;
    }

    const src = audioCtx.createBufferSource();
    src.buffer = audioBuffer;
    src.connect(lowFilter);
    src.start(nextPlayTime);
    nextPlayTime += audioBuffer.duration;

    const bufMs = Math.max(0, Math.round((nextPlayTime - now) * 1000));
    statBuf.textContent = `${bufMs}ms`;
  }

  function connectWs() {
    if (ws) {
      try { ws.close(); } catch (_) {}
      ws = null;
    }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${location.host}/ws`;
    setStatus("در حال اتصال...", false);

    ws = new WebSocket(url);
    ws.binaryType = "arraybuffer";

    ws.onopen = () => {
      setStatus("متصل و در حال پخش", true);
      if (pingTimer) clearInterval(pingTimer);
      pingTimer = setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send(JSON.stringify({ type: "ping", ts: performance.now() }));
        }
      }, 2000);
    };

    ws.onmessage = (ev) => {
      if (typeof ev.data === "string") {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "config") {
            sampleRate = msg.sampleRate || 48000;
            channels = msg.channels || 2;
            statRate.textContent = `${Math.round(sampleRate / 1000)}k ${channels === 1 ? "Mono" : "Stereo"}`;
            if (audioCtx) {
              nextPlayTime = audioCtx.currentTime + targetBufferSec;
            }
          } else if (msg.type === "pong" && typeof msg.ts === "number") {
            const rtt = Math.round(performance.now() - msg.ts);
            statPing.textContent = `${rtt}ms`;
          }
        } catch (_) {}
      } else if (ev.data instanceof ArrayBuffer) {
        playPcmChunk(ev.data);
      }
    };

    ws.onclose = () => {
      if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
      if (!userStopped && isPlaying) {
        setStatus("قطع شد، تلاش مجدد...", false);
        reconnectTimer = setTimeout(connectWs, 1500);
      } else {
        setStatus("قطع شده", false);
      }
    };
  }

  function startSpeaker() {
    userStopped = false;
    isPlaying = true;
    powerBtn.classList.add("active");
    powerIcon.textContent = "⏹";
    powerLabel.textContent = "توقف پخش";
    initAudioContext();
    requestWakeLock();
    connectWs();
  }

  function stopSpeaker() {
    userStopped = true;
    isPlaying = false;
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
    }
    if (ws) {
      try { ws.close(); } catch (_) {}
      ws = null;
    }
    releaseWakeLock();
    powerBtn.classList.remove("active");
    powerIcon.textContent = "🔊";
    powerLabel.textContent = "شروع پخش";
    statBuf.textContent = "--";
    statPing.textContent = "--";
    setStatus("متوقف شد", false);
  }

  powerBtn.addEventListener("click", () => {
    if (isPlaying) stopSpeaker();
    else startSpeaker();
  });
})();
