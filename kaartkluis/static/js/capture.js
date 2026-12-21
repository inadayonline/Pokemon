/* KaartKluis · verificatie vastleggen: live camera, video van 8 seconden en foto's van voor- en achterkant.
   Bestaande foto's kiezen kan alleen in de lokale testmodus (de server controleert dat ook). */
(() => {
  "use strict";
  const root = document.querySelector("[data-capture]");
  if (!root) return;

  const RECORD_SECONDS = 8;
  const $ = (sel) => root.querySelector(sel);
  const video = $("video");
  const finder = $(".viewfinder");
  const placeholder = $("[data-placeholder]");
  const status = $("[data-status]");
  const errorBox = $("[data-error]");
  const submitBtn = $("[data-submit]");
  const recordBtn = $("[data-record]");
  const snapBtns = root.querySelectorAll("[data-snap]");
  const state = { stream: null, recorder: null, files: {}, source: {}, expired: false, busy: false };
  const required = ["front", "back", "video"];

  const say = (text) => { status.textContent = text; };
  const fail = (text) => { errorBox.textContent = text || ""; };

  function preview(kind, blob) {
    const slot = root.querySelector(`[data-shot="${kind}"]`);
    slot.replaceChildren();
    const url = URL.createObjectURL(blob);
    let media;
    if (kind === "video") {
      media = document.createElement("video");
      media.src = url; media.muted = true; media.loop = true; media.playsInline = true; media.autoplay = true;
    } else {
      media = document.createElement("img");
      media.src = url; media.alt = kind === "front" ? "Voorkant" : "Achterkant";
    }
    const label = document.createElement("span");
    label.className = "lbl";
    label.textContent = { video: "Video", front: "Voorkant", back: "Achterkant" }[kind];
    slot.append(media, label);
    slot.classList.add("done");
  }

  function update() {
    required.forEach((k) => {
      const li = root.querySelector(`[data-check="${k}"]`);
      if (li) li.classList.toggle("done", Boolean(state.files[k]));
    });
    const devVideoOptional = state.source.front === "file" || state.source.back === "file";
    const ready = state.files.front && state.files.back && (state.files.video || devVideoOptional);
    submitBtn.disabled = !ready || state.expired || state.busy;
  }

  function set(kind, blob, source) {
    state.files[kind] = blob;
    state.source[kind] = source;
    preview(kind, blob);
    update();
  }

  async function startCamera() {
    fail("");
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      say("Deze browser geeft geen toegang tot de camera. Gebruik een recente browser; live werkt dit alleen via https.");
      return;
    }
    try {
      state.stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } },
        audio: false,
      });
    } catch (err) {
      say(err && err.name === "NotAllowedError"
        ? "Je hebt geen toestemming gegeven voor de camera. Sta het toe in je browser en probeer opnieuw."
        : "De camera kon niet starten. Is hij in gebruik door een andere app?");
      return;
    }
    video.srcObject = state.stream;
    await video.play().catch(() => {});
    placeholder.hidden = true;
    recordBtn.disabled = !window.MediaRecorder;
    snapBtns.forEach((b) => { b.disabled = false; });
    say(window.MediaRecorder ? "Camera staat aan. Leg je code naast de kaart." : "Deze browser kan geen video opnemen; probeer Chrome, Edge, Firefox of Safari 14.1+.");
  }

  function snap(kind) {
    if (!video.videoWidth) return;
    const canvas = document.createElement("canvas");
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    canvas.toBlob((blob) => {
      if (blob) set(kind, blob, "camera");
      say(kind === "front" ? "Voorkant vastgelegd." : "Achterkant vastgelegd.");
    }, "image/jpeg", 0.92);
  }

  function record() {
    if (!state.stream || state.recorder) return;
    const types = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm", "video/mp4"];
    const mime = types.find((t) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || "";
    let rec;
    try {
      rec = new MediaRecorder(state.stream, mime ? { mimeType: mime, videoBitsPerSecond: 2500000 } : undefined);
    } catch (_) {
      say("Video opnemen lukt niet in deze browser.");
      return;
    }
    const chunks = [];
    rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      finder.classList.remove("recording");
      state.recorder = null;
      recordBtn.disabled = false;
      const blob = new Blob(chunks, { type: rec.mimeType || mime || "video/webm" });
      if (blob.size > 0) { set("video", blob, "camera"); say("Video opgenomen."); }
    };
    state.recorder = rec;
    rec.start(250);
    finder.classList.add("recording");
    recordBtn.disabled = true;
    const left = root.querySelector("[data-rec-left]");
    let n = RECORD_SECONDS;
    const tick = () => {
      left.textContent = `${n}s`;
      if (n-- <= 0) { if (rec.state !== "inactive") rec.stop(); return; }
      setTimeout(tick, 1000);
    };
    tick();
    say("Opnemen: kantel de kaart langzaam en draai hem om.");
  }

  async function submit() {
    if (state.busy) return;
    fail("");
    state.busy = true;
    update();
    submitBtn.textContent = "Bezig met uploaden…";
    const form = new FormData();
    const ext = (blob) => (blob.type.includes("mp4") ? "mp4" : blob.type.includes("quicktime") ? "mov" : blob.type.includes("webm") ? "webm" : "jpg");
    for (const kind of required) {
      const blob = state.files[kind];
      if (!blob) continue;
      form.append(kind, blob, `${kind}.${ext(blob)}`);
      form.append(`${kind}_source`, state.source[kind]);
    }
    root.querySelectorAll("[data-field]").forEach((input) => form.append(input.dataset.field, input.value.trim()));
    try {
      const res = await fetch(root.dataset.submitUrl, {
        method: "POST", body: form, credentials: "same-origin",
        headers: { "X-CSRF-Token": root.dataset.csrf, Accept: "application/json" },
      });
      let data = {};
      try { data = await res.json(); } catch (_) { /* geen JSON */ }
      if (res.ok && data.redirect) {
        if (state.stream) state.stream.getTracks().forEach((t) => t.stop());
        window.location = data.redirect;
        return;
      }
      fail(data.error || (res.status === 413 ? "De bestanden zijn te groot." : `Indienen mislukt (fout ${res.status}).`));
    } catch (_) {
      fail("Geen verbinding met de server. Probeer het opnieuw.");
    }
    state.busy = false;
    submitBtn.textContent = "Indienen ter controle";
    update();
  }

  $("[data-start]").addEventListener("click", startCamera);
  recordBtn.addEventListener("click", record);
  snapBtns.forEach((b) => b.addEventListener("click", () => snap(b.dataset.snap)));
  submitBtn.addEventListener("click", submit);
  root.querySelectorAll("input[data-file]").forEach((input) => {
    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      if (file) set(input.dataset.file, file, "file");
    });
  });
  document.addEventListener("countdown:expired", () => {
    state.expired = true;
    update();
    fail("De code is verlopen. Ga terug naar je kaart en start de verificatie opnieuw voor een nieuwe code.");
  });
  window.addEventListener("pagehide", () => { if (state.stream) state.stream.getTracks().forEach((t) => t.stop()); });
  update();
})();
