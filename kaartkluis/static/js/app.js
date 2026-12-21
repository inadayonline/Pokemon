/* KaartKluis · algemene interactie: bevestigen, zoeksuggesties, aftellen, filters en lijngrafieken. */
(() => {
  "use strict";

  const euro = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR" });
  const euroShort = new Intl.NumberFormat("nl-NL", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
  const dayFmt = new Intl.DateTimeFormat("nl-NL", { day: "numeric", month: "short", year: "numeric" });
  const axisFmt = new Intl.DateTimeFormat("nl-NL", { day: "numeric", month: "short" });
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };

  /* ---------- bevestigen vóór onomkeerbare acties ---------- */
  document.addEventListener("submit", (e) => {
    const msg = e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  /* ---------- menu sluiten bij klik erbuiten ---------- */
  document.addEventListener("click", (e) => {
    document.querySelectorAll("details.menu[open]").forEach((d) => {
      if (!d.contains(e.target)) d.removeAttribute("open");
    });
  });

  /* ---------- zoeksuggesties in de kop ---------- */
  document.querySelectorAll("input[data-autocomplete]").forEach((input) => {
    const list = input.parentElement.querySelector(".ac-list");
    let timer = null, active = -1, last = "", controller = null;

    const close = () => { list.hidden = true; active = -1; };
    const highlight = () => {
      [...list.children].forEach((a, i) => a.classList.toggle("active", i === active));
    };
    const render = (results) => {
      list.replaceChildren();
      results.forEach((r) => {
        const a = el("a");
        a.href = `/kaart/${encodeURIComponent(r.id)}`;
        const img = el("img");
        img.src = r.image; img.alt = ""; img.loading = "lazy";
        const text = el("div");
        text.append(el("div", null, r.name), el("div", "meta", `${r.set} · ${r.number}${r.total ? "/" + r.total : ""}${r.price ? " · " + euro.format(r.price) : ""}`));
        a.append(img, text);
        list.append(a);
      });
      list.hidden = results.length === 0;
      active = -1;
    };
    input.addEventListener("input", () => {
      clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 2) { close(); return; }
      timer = setTimeout(async () => {
        if (q === last) return;
        last = q;
        if (controller) controller.abort();
        controller = new AbortController();
        try {
          const res = await fetch(`/api/zoek?q=${encodeURIComponent(q)}`, { signal: controller.signal });
          if (res.ok) render((await res.json()).results || []);
        } catch (_) { /* afgebroken of offline */ }
      }, 160);
    });
    input.addEventListener("keydown", (e) => {
      const items = list.children;
      if (list.hidden || !items.length) return;
      if (e.key === "ArrowDown") { active = (active + 1) % items.length; highlight(); e.preventDefault(); }
      else if (e.key === "ArrowUp") { active = (active - 1 + items.length) % items.length; highlight(); e.preventDefault(); }
      else if (e.key === "Enter" && active >= 0) { window.location = items[active].href; e.preventDefault(); }
      else if (e.key === "Escape") close();
    });
    input.addEventListener("blur", () => setTimeout(close, 150));
    input.addEventListener("focus", () => { if (list.children.length && input.value.trim().length >= 2) list.hidden = false; });
  });

  /* ---------- aftellen (verificatiecode) ---------- */
  document.querySelectorAll("[data-countdown]").forEach((node) => {
    const end = Date.now() + Number(node.dataset.countdown) * 1000;
    const tick = () => {
      const left = Math.max(0, Math.round((end - Date.now()) / 1000));
      if (left === 0) {
        node.textContent = node.dataset.expiredText || "0:00";
        document.dispatchEvent(new CustomEvent("countdown:expired"));
        return;
      }
      node.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
      setTimeout(tick, 1000);
    };
    tick();
  });

  /* ---------- set-pagina: heb ik / mis ik ---------- */
  document.querySelectorAll("[data-filter-tabs]").forEach((tabs) => {
    tabs.addEventListener("click", (e) => {
      const a = e.target.closest("a[data-show]");
      if (!a) return;
      e.preventDefault();
      tabs.querySelectorAll("a").forEach((x) => x.classList.toggle("active", x === a));
      const show = a.dataset.show;
      document.querySelectorAll("[data-owned]").forEach((n) => {
        n.hidden = show !== "all" && n.dataset.owned !== show;
      });
    });
  });

  /* ---------- afrekenen: herberekenen bij keuze voor het controlecentrum ---------- */
  document.querySelectorAll("input[data-autorecalc]").forEach((box) => {
    box.addEventListener("change", () => {
      const btn = box.form && box.form.querySelector("[data-recalc]");
      if (btn) btn.click();
    });
  });

  /* ---------- bestelling: betaalstatus volgen tot hij definitief is ---------- */
  document.querySelectorAll("[data-poll]").forEach((node) => {
    const waiting = ["open", "pending", "created", "authorized"];
    let tries = 0;
    const poll = async () => {
      tries += 1;
      try {
        const res = await fetch(node.dataset.poll, { credentials: "same-origin" });
        const data = await res.json();
        if (!waiting.includes(data.status)) { window.location.reload(); return; }
      } catch (_) { /* volgende poging */ }
      if (tries < 60) setTimeout(poll, tries < 10 ? 2000 : 5000);
    };
    setTimeout(poll, 2000);
  });

  /* ---------- lijngrafiek (één reeks: geen legenda, kruisdraad met tooltip) ---------- */
  const SVG = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs) => {
    const n = document.createElementNS(SVG, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  };
  const niceTicks = (min, max, count) => {
    if (min === max) { min = min * 0.9; max = max * 1.1 || 1; }
    const span = max - min;
    const raw = span / count;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((s) => s * mag).find((s) => span / s <= count) || mag * 10;
    const lo = Math.floor(min / step) * step;
    const hi = Math.ceil(max / step) * step;
    const ticks = [];
    for (let v = lo; v <= hi + step / 2; v += step) ticks.push(Number(v.toFixed(6)));
    return ticks;
  };

  function drawChart(box) {
    const points = JSON.parse(box.dataset.chart).filter((p) => p.value != null)
      .map((p) => ({ date: new Date(p.day + "T12:00:00"), value: Number(p.value), day: p.day }));
    if (points.length < 2) return;
    const unit = box.dataset.label || "Waarde";
    const fmt = (v) => (Math.abs(v) >= 1000 ? euroShort.format(v) : euro.format(v));

    const render = () => {
      box.replaceChildren();
      const W = Math.max(280, box.clientWidth);
      const H = 220, pad = { t: 12, r: 12, b: 26, l: 64 };
      const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
      const values = points.map((p) => p.value);
      const ticks = niceTicks(Math.min(...values), Math.max(...values), 4);
      const y0 = ticks[0], y1 = ticks[ticks.length - 1];
      const t0 = points[0].date.getTime(), t1 = points[points.length - 1].date.getTime();
      const x = (d) => pad.l + ((d.getTime() - t0) / Math.max(1, t1 - t0)) * iw;
      const y = (v) => pad.t + ih - ((v - y0) / Math.max(1e-9, y1 - y0)) * ih;

      const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", "aria-hidden": "true" });
      svg.style.height = H + "px";
      const grid = svgEl("g", { class: "grid" });
      const axis = svgEl("g", { class: "axis" });
      const wholeSteps = ticks.length > 1 && ticks[1] - ticks[0] >= 1;
      ticks.forEach((v) => {
        grid.append(svgEl("line", { x1: pad.l, x2: W - pad.r, y1: y(v), y2: y(v) }));
        const t = svgEl("text", { x: pad.l - 8, y: y(v) + 4, "text-anchor": "end" });
        t.textContent = wholeSteps ? euroShort.format(v) : fmt(v);
        axis.append(t);
      });
      const nLabels = Math.min(5, Math.max(2, Math.floor(iw / 110)));
      for (let i = 0; i < nLabels; i++) {
        const p = points[Math.round((i / (nLabels - 1)) * (points.length - 1))];
        const t = svgEl("text", { x: x(p.date), y: H - 6, "text-anchor": i === 0 ? "start" : i === nLabels - 1 ? "end" : "middle" });
        t.textContent = axisFmt.format(p.date);
        axis.append(t);
      }
      const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.value).toFixed(1)}`).join("");
      const area = `${line}L${x(points[points.length - 1].date).toFixed(1)},${pad.t + ih}L${pad.l},${pad.t + ih}Z`;
      svg.append(grid, svgEl("path", { class: "area", d: area }), svgEl("path", { class: "series", d: line }), axis);

      const cross = svgEl("line", { class: "cross", y1: pad.t, y2: pad.t + ih, visibility: "hidden" });
      const dot = svgEl("circle", { class: "dot", r: 5, visibility: "hidden" });
      svg.append(cross, dot);
      const tip = el("div", "chart-tip");
      tip.hidden = true;
      const tipValue = el("strong"), tipDate = el("span");
      tip.append(tipValue, tipDate);
      box.append(svg, tip);

      let current = -1;
      const show = (i) => {
        current = i;
        const p = points[i];
        const px = x(p.date), py = y(p.value);
        const scale = box.clientWidth / W;
        cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
        dot.setAttribute("cx", px); dot.setAttribute("cy", py); dot.setAttribute("visibility", "visible");
        tipValue.textContent = euro.format(p.value);
        tipDate.textContent = `${unit} · ${dayFmt.format(p.date)}`;
        tip.hidden = false;
        const left = Math.min(Math.max(px * scale, 70), box.clientWidth - 70);
        tip.style.left = left + "px";
        tip.style.top = py + "px";
      };
      const hide = () => {
        current = -1;
        cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true;
      };
      const nearest = (clientX) => {
        const rect = svg.getBoundingClientRect();
        const sx = ((clientX - rect.left) / rect.width) * W;
        let best = 0, bestD = Infinity;
        points.forEach((p, i) => { const d = Math.abs(x(p.date) - sx); if (d < bestD) { bestD = d; best = i; } });
        return best;
      };
      svg.addEventListener("pointermove", (e) => show(nearest(e.clientX)));
      svg.addEventListener("pointerleave", hide);
      box.tabIndex = 0;
      box.onkeydown = (e) => {
        if (e.key === "ArrowRight") { show(Math.min(points.length - 1, current + 1)); e.preventDefault(); }
        else if (e.key === "ArrowLeft") { show(Math.max(0, current < 0 ? points.length - 1 : current - 1)); e.preventDefault(); }
        else if (e.key === "Escape") hide();
      };
      box.onblur = hide;
    };

    render();
    let lastW = box.clientWidth;
    new ResizeObserver(() => {
      if (Math.abs(box.clientWidth - lastW) > 4) { lastW = box.clientWidth; render(); }
    }).observe(box);
  }
  document.querySelectorAll(".chart[data-chart]").forEach(drawChart);
})();

/* ---------- holo-kaarten: kantelen en glans volgen de muis ----------
   Zet --rx/--ry (kanteling) en --mx/--my (positie) op het element; de folie en glans staan in site.css.
   Alleen met een muis, en niet als iemand 'minder beweging' heeft ingesteld. */
(function () {
  const fine = window.matchMedia("(hover: hover) and (pointer: fine)").matches;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (!fine || reduce) return;
  const SELECTOR = ".tile .art, .card-art, .holo-card";
  const PROPS = ["--rx", "--ry", "--mx", "--my"];
  let active = null;
  let last = null;
  let frame = 0;

  function apply() {
    frame = 0;
    if (!active || !last) return;
    const r = active.getBoundingClientRect();
    const px = Math.min(Math.max((last.clientX - r.left) / r.width, 0), 1);
    const py = Math.min(Math.max((last.clientY - r.top) / r.height, 0), 1);
    const max = active.classList.contains("card-art") ? 9 : 14;   // grote kaart iets rustiger
    active.style.setProperty("--rx", ((0.5 - py) * max).toFixed(2) + "deg");
    active.style.setProperty("--ry", ((px - 0.5) * max).toFixed(2) + "deg");
    active.style.setProperty("--mx", (px * 100).toFixed(1) + "%");
    active.style.setProperty("--my", (py * 100).toFixed(1) + "%");
  }
  function release(el) {
    el.classList.remove("is-tilting");
    PROPS.forEach((p) => el.style.removeProperty(p));
  }
  document.addEventListener("pointerover", (e) => {
    const el = e.target.closest(SELECTOR);
    if (el === active) return;
    if (active) release(active);
    active = el;
    if (el) el.classList.add("is-tilting");
  });
  document.addEventListener("pointermove", (e) => {
    if (!active) return;
    last = e;
    if (!frame) frame = requestAnimationFrame(apply);
  }, { passive: true });
  document.addEventListener("pointerout", (e) => {
    if (active && !active.contains(e.relatedTarget)) { release(active); active = null; }
  });
})();

/* ---------- kapotte kaartafbeeldingen: toon de lege kaart in plaats van een gebroken plaatje ---------- */
(function () {
  const FALLBACK = "/static/img/kaart-placeholder.svg";
  function swap(img) {
    if (img.dataset.fallback) return;
    img.dataset.fallback = "1";
    img.src = FALLBACK;
  }
  document.addEventListener("error", (e) => {
    if (e.target instanceof HTMLImageElement) swap(e.target);
  }, true);
  document.querySelectorAll("img").forEach((img) => {
    if (img.complete && img.naturalWidth === 0 && img.getAttribute("src")) swap(img);
  });
})();
