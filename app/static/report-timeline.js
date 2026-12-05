(() => {
  const root = document.getElementById("keyframe-replay");
  const dataEl = document.getElementById("replay-data");
  if (!root || !dataEl) return;

  let frames;
  try {
    frames = JSON.parse(dataEl.textContent || "[]");
  } catch {
    return;
  }
  if (!Array.isArray(frames) || frames.length === 0) return;

  const zh = document.documentElement.lang.startsWith("zh");
  const labels = {
    frame: zh ? "关键帧" : "Keyframe",
    play: zh ? "播放" : "Play",
    pause: zh ? "暂停" : "Pause",
    playing: zh ? "正在播放。" : "Playing.",
    paused: zh ? "已暂停。" : "Paused.",
    end: zh ? "已到最后一张关键帧。" : "End of the keyframe timeline."
  };

  const img = document.getElementById("replay-image");
  const missing = document.getElementById("replay-missing");
  const counter = document.getElementById("replay-counter");
  const timeEl = document.getElementById("replay-time");
  const captionEl = document.getElementById("replay-caption");
  const stepEl = document.getElementById("replay-step");
  const detailEl = document.getElementById("replay-detail");
  const churnEl = document.getElementById("replay-churn");
  const askBtn = document.getElementById("replay-ask");
  const prevBtn = document.getElementById("replay-prev");
  const playBtn = document.getElementById("replay-play");
  const nextBtn = document.getElementById("replay-next");
  const speedEl = document.getElementById("replay-speed");
  const progress = document.getElementById("replay-progress");
  const track = document.getElementById("replay-track");
  const statusEl = document.getElementById("replay-status");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  let index = 0;
  let timer = null;
  let playing = false;
  let speedValue = 1;
  const BASE_MS = 1600;

  function timeText(frame) {
    return `${Number(frame.atSeconds || 0).toFixed(1)}s`;
  }

  function announce(message) {
    if (statusEl) statusEl.textContent = message;
  }

  function buildTrack() {
    if (!track) return;
    track.replaceChildren();
    frames.forEach((frame, position) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "replay-dot";
      button.dataset.index = String(position);
      const time = document.createElement("span");
      time.className = "replay-dot-time";
      time.textContent = timeText(frame);
      const label = document.createElement("span");
      label.textContent = frame.label || String(position + 1);
      button.append(time, label);
      button.setAttribute("aria-label", `${timeText(frame)} · ${frame.label || String(position + 1)}`);
      button.addEventListener("click", () => {
        pause(false);
        show(position, true);
      });
      item.append(button);
      track.append(item);
    });
  }

  function markTrack() {
    if (!track) return;
    for (const button of track.querySelectorAll(".replay-dot")) {
      if (Number(button.dataset.index) === index) button.setAttribute("aria-current", "step");
      else button.removeAttribute("aria-current");
    }
  }

  function highlightStep(frame) {
    if (!frame.stepIndex) return;
    const journey = document.querySelector(".journey");
    const step = journey ? journey.children[frame.stepIndex - 1] : null;
    if (!step) return;
    step.classList.add("highlight");
    step.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth", block: "center" });
    window.setTimeout(() => step.classList.remove("highlight"), 2400);
  }

  function show(position, userAction) {
    index = Math.max(0, Math.min(frames.length - 1, position));
    const frame = frames[index];
    if (img) {
      img.hidden = false;
      if (missing) missing.hidden = true;
      img.alt = frame.caption || frame.label || labels.frame;
      if (img.getAttribute("src") !== frame.src) img.src = frame.src;
    }
    if (counter) counter.textContent = `${index + 1} / ${frames.length}`;
    if (timeEl) timeEl.textContent = timeText(frame);
    if (captionEl) captionEl.textContent = frame.caption || frame.label || "";
    if (stepEl) stepEl.textContent = frame.step || labels.frame;
    if (detailEl) detailEl.textContent = frame.detail || frame.action || "";
    if (churnEl) {
      churnEl.replaceChildren();
      for (const item of frame.churn || []) {
        const entry = document.createElement("li");
        entry.className = `severity-${item.severity}`;
        const moment = document.createElement("strong");
        moment.textContent = item.moment;
        const why = document.createElement("p");
        why.textContent = item.why;
        entry.append(moment, why);
        churnEl.append(entry);
      }
      churnEl.hidden = churnEl.childElementCount === 0;
    }
    if (askBtn) {
      const input = document.getElementById("ask-question");
      askBtn.hidden = !input || input.disabled || !frame.step;
    }
    if (progress) {
      progress.value = index + 1;
      progress.textContent = `${index + 1} / ${frames.length}`;
    }
    markTrack();
    if (userAction) highlightStep(frame);
    const nextFrame = frames[(index + 1) % frames.length];
    if (nextFrame) {
      const preload = new Image();
      preload.src = nextFrame.src;
    }
  }

  function pause(announceIt) {
    if (timer !== null) {
      window.clearInterval(timer);
      timer = null;
    }
    playing = false;
    if (playBtn) {
      playBtn.setAttribute("aria-pressed", "false");
      playBtn.textContent = labels.play;
    }
    if (announceIt) announce(labels.paused);
  }

  function startTimer() {
    if (timer !== null) window.clearInterval(timer);
    timer = window.setInterval(() => {
      if (!playing) return;
      if (index >= frames.length - 1) {
        pause(false);
        announce(labels.end);
        return;
      }
      show(index + 1, false);
    }, BASE_MS / speedValue);
  }

  function play() {
    if (frames.length < 2) return;
    if (index >= frames.length - 1) show(0, false);
    playing = true;
    if (playBtn) {
      playBtn.setAttribute("aria-pressed", "true");
      playBtn.textContent = labels.pause;
    }
    announce(labels.playing);
    startTimer();
  }

  prevBtn?.addEventListener("click", () => {
    pause(false);
    show(index - 1, true);
  });

  nextBtn?.addEventListener("click", () => {
    pause(false);
    show(index + 1, true);
  });

  playBtn?.addEventListener("click", () => {
    if (playing) pause(true);
    else play();
  });

  speedEl?.addEventListener("change", () => {
    speedValue = Number(speedEl.value) || 1;
    if (playing) startTimer();
  });

  askBtn?.addEventListener("click", () => {
    const input = document.getElementById("ask-question");
    if (!input) return;
    const frame = frames[index];
    const time = timeText(frame);
    input.value = zh
      ? `第 ${index + 1} 帧（${time}，${frame.step || labels.frame}）里，体验官为什么会有这个反应？如果改掉这个点，你会继续吗？`
      : `At frame ${index + 1} (${time}, ${frame.step || labels.frame}), why did you react this way? If this were fixed, would you continue?`;
    input.focus();
    input.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth", block: "center" });
  });

  img?.addEventListener("load", () => {
    img.hidden = false;
    if (missing) missing.hidden = true;
  });

  img?.addEventListener("error", () => {
    img.hidden = true;
    if (missing) missing.hidden = false;
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden && playing) pause(false);
  });

  if (progress) progress.max = frames.length;
  buildTrack();
  show(0, false);
})();
