/* KaartKluis · kaart scannen: foto van camera of bestand -> AI leest naam en nummer -> kandidaten -> toevoegen. */
(() => {
  "use strict";
  const root = document.querySelector("[data-scan]");
  if (!root) return;

  const $ = (sel) => root.querySelector(sel);
  const video = $("video");
  const status = $("[data-status]");
  const identBox = $("[data-ident]");
  const results = $("[data-results]");
  const snapBtn = $("[data-snap]");
  const euro = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" });
  let stream = null, busy = false;
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };

  async function start() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      status.textContent = "Geen camera beschikbaar in deze browser. Kies een foto.";
      return;
    }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 } }, audio: false });
    } catch (_) {
      status.textContent = "Geen toegang tot de camera. Kies een foto of sta de camera toe.";
      return;
    }
    video.srcObject = stream;
    await video.play().catch(() => {});
    $("[data-placeholder]").hidden = true;
    snapBtn.disabled = false;
    status.textContent = "Houd de kaart in het kader, met het nummer onderaan leesbaar.";
  }

  function snap() {
    if (!video.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = video.videoWidth; c.height = video.videoHeight;
    c.getContext("2d").drawImage(video, 0, 0);
    c.toBlob((b) => b && send(b), "image/jpeg", 0.9);
  }

  function addForm(cardId) {
    const f = document.createElement("form");
    f.method = "post";
    f.action = root.dataset.addUrl;
    const fields = { csrf_token: root.dataset.csrf, card_id: cardId, quantity: "1", next: window.location.pathname };
    root.querySelectorAll("[data-opt]").forEach((s) => { fields[s.dataset.opt] = s.value; });
    for (const k in fields) {
      const i = document.createElement("input");
      i.type = "hidden"; i.name = k; i.value = fields[k];
      f.append(i);
    }
    const b = el("button", "btn btn-sm btn-primary", "Toevoegen");
    b.type = "submit";
    f.append(b);
    return f;
  }

  function show(data) {
    results.replaceChildren();
    const id = data.ident || {};
    identBox.textContent = data.message || (id.name
      ? `Gelezen: ${id.name}${id.card_number ? " · " + id.card_number + (id.set_total ? "/" + id.set_total : "") : ""}${id.set_name ? " · " + id.set_name : ""} (zekerheid: ${{ low: "laag", medium: "gemiddeld", high: "hoog" }[id.confidence] || "?"})`
      : "Niets herkend.");
    const list = data.candidates || [];
    if (!list.length && !data.message) {
      results.append(el("p", "small muted", "Geen passende kaart in de catalogus. Zoek hem handmatig op naam of nummer."));
    }
    list.forEach((c, i) => {
      const row = el("div", "row");
      row.style.alignItems = "center";
      const img = el("img", "thumb");
      img.src = c.image; img.alt = "";
      const info = el("div", "grow");
      const link = el("a", null, c.name);
      link.href = `/kaart/${encodeURIComponent(c.id)}`;
      link.style.fontWeight = "650";
      info.append(link, el("div", "small muted", `${c.set} · ${c.number}${c.total ? "/" + c.total : ""}${c.price ? " · " + euro.format(c.price) : ""}${i === 0 ? " · beste match" : ""}`));
      row.append(img, info, addForm(c.id));
      results.append(row);
    });
    if (id.is_graded_slab) {
      results.append(el("p", "note small", `Dit lijkt een gegradeerde kaart (${id.grading_company || "onbekend bedrijf"}${id.cert_number ? ", cert " + id.cert_number : ""}). Voeg hem toe en verifieer hem daarna als gegradeerde kaart.`));
    }
  }

  async function send(blob) {
    if (busy) return;
    busy = true;
    status.textContent = "Bezig met lezen…";
    const form = new FormData();
    form.append("photo", blob, "scan.jpg");
    try {
      const res = await fetch(root.dataset.url, { method: "POST", body: form, credentials: "same-origin", headers: { "X-CSRF-Token": root.dataset.csrf } });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) status.textContent = data.error || `Scannen mislukt (fout ${res.status}).`;
      else { status.textContent = "Klaar. Kies de juiste kaart."; show(data); }
    } catch (_) {
      status.textContent = "Geen verbinding met de server.";
    }
    busy = false;
  }

  $("[data-start]").addEventListener("click", start);
  snapBtn.addEventListener("click", snap);
  $("input[data-file]").addEventListener("change", (e) => { const f = e.target.files && e.target.files[0]; if (f) send(f); });
  window.addEventListener("pagehide", () => { if (stream) stream.getTracks().forEach((t) => t.stop()); });
})();
