// Video Studio UI: settings, box editing, live 9:16 preview, batch table, console.
(() => {
  "use strict";
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => [...(root || document).querySelectorAll(sel)];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  const W = 1080, H = 1920;
  const MEME = { x: 65, y: 1060, w: 950, h: 600, r: 36 };
  const BG_KEYS = ["bg_source", "bg_folder", "bg_file", "bg_preset"];
  const MEME_KEYS = ["meme_folder", "layout"];
  const INFO_KEYS = ["bg_folder", "meme_folder", "bgm_folder"];

  let S = null; // /api/state
  let cfg = {}; // settings
  let boxes = []; // project boxes with local edits
  let projectId = null;
  let active = 0;
  let busy = false;
  let busyKind = null;
  let previewMode = "layout";
  let lastResult = null;
  let batchItems = [];

  // ---------------------------------------------------------------- api / toast
  async function api(path, body, method) {
    const res = await fetch(path, {
      method: method || (body === undefined ? "GET" : "POST"),
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    let data = null;
    try { data = await res.json(); } catch (_) { /* empty */ }
    if (!res.ok) throw new Error((data && (data.error || data.detail)) || `Lỗi ${res.status}`);
    return data;
  }
  let toastTimer = null;
  function toast(message, isError) {
    const el = $("#toast");
    el.textContent = message;
    el.className = "toast" + (isError ? " err" : "");
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (el.hidden = true), isError ? 5000 : 2600);
  }
  const fail = (e) => toast(e.message || String(e), true);

  // ---------------------------------------------------------------- settings
  let pending = {};
  let saveTimer = null;
  function setSetting(key, value, immediate) {
    cfg[key] = value;
    pending[key] = value;
    sync(key);
    clearTimeout(saveTimer);
    saveTimer = setTimeout(flush, immediate ? 0 : 350);
  }
  async function flush() {
    const changes = pending;
    pending = {};
    if (!Object.keys(changes).length) return;
    try {
      cfg = await api("/api/settings", changes);
    } catch (e) { fail(e); return; }
    const keys = Object.keys(changes);
    if (keys.some((k) => BG_KEYS.includes(k))) refreshBackground();
    if (keys.some((k) => MEME_KEYS.includes(k))) loadMemes().then(renderPreview);
    if (keys.some((k) => INFO_KEYS.includes(k) || k.startsWith("nc_"))) refreshFolderInfo();
  }

  function typed(el, raw) {
    if (el.type === "checkbox") return el.checked;
    if (el.type === "number" || el.type === "range") {
      const n = Number(raw);
      return Number.isFinite(n) ? n : 0;
    }
    return raw;
  }

  function bindSettings() {
    $$("[data-setting]").forEach((el) => {
      const key = el.dataset.setting;
      if (el.classList.contains("seg")) {
        $$("button", el).forEach((b) =>
          b.addEventListener("click", () => setSetting(key, b.dataset.value))
        );
        return;
      }
      const ev = el.type === "checkbox" || el.tagName === "SELECT" ? "change" : "input";
      el.addEventListener(ev, () => {
        let value = typed(el, el.value);
        if (el.type === "number") {
          const min = Number(el.min), max = Number(el.max);
          if (el.value === "") return;
          value = Math.max(min, Math.min(max, Math.round(value)));
        }
        setSetting(key, value);
      });
    });
    $("#url").addEventListener("input", (e) => setSetting("url", e.target.value.trim()));
    $("#url").addEventListener("keydown", (e) => { if (e.key === "Enter") scan(); });
    $("#batchUrls").addEventListener("input", (e) => { setSetting("batch_urls", e.target.value); countLinks(); });
  }

  function evalCond(cond) {
    const [k, v] = cond.split("=");
    return String(cfg[k]) === v;
  }

  function sync(changedKey) {
    $$("[data-setting]").forEach((el) => {
      const key = el.dataset.setting;
      const value = cfg[key];
      if (el.classList.contains("seg")) {
        $$("button", el).forEach((b) => b.classList.toggle("active", b.dataset.value === String(value)));
      } else if (el !== document.activeElement || el.type === "range" || el.type === "checkbox") {
        if (el.type === "checkbox") el.checked = !!value;
        else if (value !== undefined && el.value !== String(value)) el.value = value;
      }
    });
    $$("[data-show]").forEach((el) => (el.hidden = !evalCond(el.dataset.show)));
    $$("[data-hide]").forEach((el) => (el.hidden = evalCond(el.dataset.hide)));
    $("#speedLabel").textContent = Number(cfg.speed).toFixed(2) + "x";
    $("#bgmLabel").textContent = cfg.bgm_volume + "%";
    $("#cardWidthLabel").textContent = cfg.card_width + "%";
    const dark = cfg.card_theme === "dark";
    $("#btnTheme").innerHTML = icon(dark ? "moon" : "sun") + `<span>${dark ? "Tối" : "Sáng"}</span>`;
    // voices
    const pool = cfg.voice_pool || [];
    $("#poolCount").textContent = pool.length;
    $("#poolLabel").textContent = `Random giọng (${pool.length})`;
    $$(".voice").forEach((row) => {
      const on = pool.includes(row.dataset.id);
      row.classList.toggle("on", on);
      $("input", row).checked = on;
    });
    if ($("#voicePost").value !== cfg.voice_post) $("#voicePost").value = cfg.voice_post;
    if ($("#voiceComment").value !== cfg.voice_comment) $("#voiceComment").value = cfg.voice_comment;
    $$(".preset").forEach((p) => p.classList.toggle("on", p.dataset.id === cfg.bg_preset));
    if (changedKey && changedKey.startsWith("nc_")) renderCloud();
    // gpu chip
    const gpu = $("#chipGpu");
    const nv = S && S.nvenc && cfg.nvenc;
    gpu.innerHTML = icon("cpu") + (nv ? "GPU NVENC" : "CPU x264");
    gpu.className = "chip" + (nv ? " ok" : "");
    if (["layout", "card_theme", "card_width", "card_style"].includes(changedKey)) {
      renderPreview();
      if (changedKey !== "layout" && changedKey !== "card_width") renderBoxes();
    }
  }

  // ---------------------------------------------------------------- voices
  const player = new Audio();
  let playingBtn = null;
  function setPlayIcon(btn, state) {
    if (!btn) return;
    const name = state === "load" ? "loader" : state === "play" ? "pause" : "play";
    const svg = icon(name, state === "load" ? "spin" : "");
    if (btn.classList.contains("listen")) {
      btn.innerHTML = svg + (state === "play" ? "Dừng" : "Nghe thử");
    } else btn.innerHTML = svg;
  }
  player.addEventListener("ended", () => { setPlayIcon(playingBtn, "idle"); playingBtn = null; });
  async function playTts(btn, body) {
    if (playingBtn === btn) {
      player.pause();
      setPlayIcon(btn, "idle");
      playingBtn = null;
      return;
    }
    if (playingBtn) { player.pause(); setPlayIcon(playingBtn, "idle"); }
    playingBtn = btn;
    setPlayIcon(btn, "load");
    try {
      const data = await api("/api/tts", { ...body, speed: cfg.speed });
      if (playingBtn !== btn) return;
      player.src = data.url;
      await player.play();
      setPlayIcon(btn, "play");
    } catch (e) {
      setPlayIcon(btn, "idle");
      playingBtn = null;
      fail(e);
    }
  }

  function buildVoices() {
    const list = $("#voiceList");
    list.innerHTML = S.voices.map((v) => `
      <div class="voice" data-id="${esc(v.id)}">
        <input type="checkbox" tabindex="-1">
        <div class="name">${esc(v.name)}<div class="vtag">${esc(v.tag)}</div></div>
        <button class="play" title="Nghe thử">${icon("play")}</button>
      </div>`).join("");
    $$(".voice", list).forEach((row) => {
      row.addEventListener("click", (e) => {
        if (e.target.closest(".play")) return;
        const id = row.dataset.id;
        const pool = [...(cfg.voice_pool || [])];
        const i = pool.indexOf(id);
        if (i >= 0) { if (pool.length > 1) pool.splice(i, 1); else return toast("Pool cần ít nhất 1 giọng."); }
        else pool.push(id);
        setSetting("voice_pool", pool);
      });
      $(".play", row).addEventListener("click", (e) => playTts(e.currentTarget, { voice: row.dataset.id }));
    });
    const options = S.voices.map((v) => `<option value="${esc(v.id)}">${esc(v.name)} — ${esc(v.tag)}</option>`).join("");
    $("#voicePost").innerHTML = options;
    $("#voiceComment").innerHTML = options;
    $("#voicePost").addEventListener("change", (e) => setSetting("voice_post", e.target.value));
    $("#voiceComment").addEventListener("change", (e) => setSetting("voice_comment", e.target.value));
    $$("[data-play]").forEach((b) =>
      b.addEventListener("click", () => playTts(b, { voice: $("#" + b.dataset.play).value }))
    );
    $("#poolTop").onclick = (e) => { e.preventDefault(); setSetting("voice_pool", S.voices.slice(2, 5).map((v) => v.id)); };
    $("#poolAll").onclick = (e) => { e.preventDefault(); setSetting("voice_pool", S.voices.map((v) => v.id)); };
    $("#poolNone").onclick = (e) => { e.preventDefault(); setSetting("voice_pool", [S.voices[0].id]); };
  }

  function voiceForBox(box) {
    if (cfg.voice_mode === "fixed") return box.kind === "post" ? cfg.voice_post : cfg.voice_comment;
    const pool = cfg.voice_pool && cfg.voice_pool.length ? cfg.voice_pool : ["edge:hoaimy"];
    return pool[Math.floor(Math.random() * pool.length)];
  }

  // ---------------------------------------------------------------- presets
  function buildPresets() {
    $("#presetCount").textContent = `${S.presets.length} Presets 3D`;
    $("#presetGrid").innerHTML = S.presets.map((p) => `
      <button class="preset" data-id="${esc(p.id)}" title="${esc(p.name)} — ${esc(p.desc)}">
        <img loading="lazy" src="/api/presets/${esc(p.id)}/thumb.jpg" alt="">
        <div class="txt"><div class="t">${esc(p.name)}</div><div class="d">${esc(p.desc)}</div></div>
        <i class="pdot" style="background:${esc(p.color)}"></i>
      </button>`).join("");
    $$(".preset").forEach((b) => b.addEventListener("click", () => {
      setSetting("bg_preset", b.dataset.id, true);
      showPreviewMode("layout");
    }));
  }

  // ---------------------------------------------------------------- boxes
  let activeStep = null; // index of the line shown in the preview (line-by-line boxes)
  let memes = []; // [{name, url, kind}] from /api/memes
  const SIDE_ICON = { left: "◀", center: "•", right: "▶" };

  async function loadMemes() {
    try { memes = await api("/api/memes"); } catch (_) { memes = []; }
    $$(".meme-sel").forEach((sel) => fillMemeSelect(sel, sel.value));
  }

  function fillMemeSelect(sel, value) {
    sel.innerHTML = `<option value="">— Không meme —</option><option value="random">🎲 Meme ngẫu nhiên</option>` +
      memes.map((m) => `<option value="${esc(m.name)}">${esc(m.name)}</option>`).join("");
    if (value && value !== "random" && !memes.some((m) => m.name === value)) {
      sel.insertAdjacentHTML("beforeend", `<option value="${esc(value)}">${esc(value)} (không thấy)</option>`);
    }
    sel.value = value || "";
    sel.classList.toggle("on", !!value);
  }

  function loadProject(project) {
    projectId = project.id;
    boxes = project.boxes.map((b) => ({ ...b, steps: (b.steps || []).map((s) => ({ ...s })) }));
    active = 0;
    activeStep = null;
    renderBoxes();
    renderPreview();
    switchTab("boxes");
  }

  function cardElement(box, width, opts) {
    opts = opts || {};
    if (cfg.card_style === "screenshot" && box.shot_url && opts.reveal == null) {
      const img = document.createElement("img");
      img.src = box.shot_url;
      img.style.width = (width || 480) + "px";
      img.style.display = "block";
      img.style.borderRadius = "14px";
      return img;
    }
    return renderCard(opts.showFooter === false ? { ...box, show_footer: false } : box,
      { theme: cfg.card_theme, width: width || 480, reveal: opts.reveal });
  }

  function fillThumb(el, box) {
    const thumb = $(".box-thumb", el);
    thumb.innerHTML = "";
    const scaler = document.createElement("div");
    scaler.className = "scaler";
    const card = cardElement(box, 480, box.reveal && box.steps.length ? { reveal: box.steps[box.steps.length - 1].y } : {});
    scaler.appendChild(card);
    const scale = (thumb.clientWidth - 12) / 480 || 0.32;
    scaler.style.transform = `scale(${scale})`;
    scaler.style.width = "480px";
    thumb.appendChild(scaler);
  }

  function boxLabel(box, index) {
    return box.kind === "post" ? "BÀI GỐC" : `COMMENT #${index}`;
  }

  function stepsHtml(box) {
    const img = (box.image_urls || [])[0];
    const rows = box.steps.map((st, j) => `
      <div class="step-row ${activeStep === j ? "on" : ""}" data-j="${j}">
        <span class="step-num">${j + 1}</span>
        <button class="side-btn" title="Vị trí người nói (trái / giữa / phải) — mỗi người nói một giọng">${SIDE_ICON[st.side || "center"]}</button>
        <input type="text" class="step-user" value="${esc(st.user || "")}" placeholder="người nói" spellcheck="false" title="Tên người dùng / người nói (không đọc)">
        <input type="text" class="step-text" value="${esc(st.text)}" placeholder="Chữ đọc cho dòng ${j + 1} (trống = im lặng 1.2s)" spellcheck="false">
        <select class="meme-sel mini" title="Meme hiện ở dòng này"></select>
        <button class="icon-btn step-del" title="Xoá vạch cắt này">${icon("x")}</button>
      </div>`).join("");
    const cuts = box.steps.map((st, j) => `
      <div class="cut ${j === box.steps.length - 1 ? "last" : ""}" data-j="${j}" style="top:${st.y * 100}%"><span>${j + 1}</span></div>`).join("");
    return `
      <div class="steps">
        <div class="steps-pic" title="Bấm vào ảnh để thêm vạch cắt; kéo vạch để chỉnh">
          <img src="${esc(img)}" draggable="false">${cuts}
        </div>
        <div class="steps-side">
          <div class="steps-head small muted">Chú thích ở trên đọc trước, rồi ảnh hiện dần tới từng vạch đỏ trong lúc đọc dòng tương ứng. Cột “người nói” không được đọc; mỗi người nói khác nhau dùng một giọng.</div>
          ${rows}
          <div class="row gap-s steps-actions">
            <button class="btn btn-ghost btn-sm steps-auto" title="Tách lại dòng theo ảnh và đọc chữ bằng VietOCR">${icon("sparkles")}Tách + đọc chữ</button>
            <button class="btn btn-ghost btn-sm steps-read" title="Giữ các vạch hiện tại, chỉ đọc lại chữ (VietOCR)">${icon("search")}Đọc chữ (giữ vạch)</button>
            <button class="btn btn-ghost btn-sm steps-add">${icon("plus")}Thêm dòng</button>
          </div>
        </div>
      </div>`;
  }

  function renderBoxes() {
    const list = $("#boxList");
    $("#boxTotal").textContent = boxes.length;
    updateSelCount();
    if (!boxes.length) {
      list.innerHTML = `<div class="empty"><div class="big">Chưa có box nào</div>Dán link bài viết Threads ở cột trái rồi bấm <b>“1. Quét bài viết”</b>.<br>Bài gốc và các bình luận nhiều tim nhất sẽ hiện ở đây để bạn sửa chữ, sắp xếp và nghe thử.</div>`;
      return;
    }
    let commentNo = 0;
    list.innerHTML = boxes.map((box, i) => {
      const num = box.kind === "post" ? 0 : ++commentNo;
      const hasPic = box.image_urls && box.image_urls.length;
      return `
      <div class="box ${i === active ? "active" : ""} ${box.selected ? "" : "off"}" data-i="${i}">
        <div class="box-ctl">
          <input type="checkbox" class="sel" ${box.selected ? "checked" : ""} title="Dùng box này">
          <button class="up" title="Lên" ${i === 0 ? "disabled" : ""}>${icon("arrowUp")}</button>
          <button class="down" title="Xuống" ${i === boxes.length - 1 ? "disabled" : ""}>${icon("arrowDown")}</button>
        </div>
        <div class="box-thumb"></div>
        <div class="box-main">
          <div class="box-top">
            <span class="tag ${box.kind === "post" ? "post" : ""}">${boxLabel(box, num)}</span>
            <span class="author">@${esc(box.author || "unknown")}</span>
            <span class="likes">${icon("heart")}${formatCount(box.likes)}</span>
            ${i === active ? '<span class="viewing">Đang xem trên 9:16</span>' : ""}
            <button class="btn btn-ghost btn-sm listen">${icon("volume")}Nghe thử</button>
          </div>
          <textarea rows="2" spellcheck="false" placeholder="${box.reveal ? "Chú thích bài (đọc trước khi ảnh hiện ra)" : ""}">${esc(box.text)}</textarea>
          <div class="box-tools">
            ${hasPic ? `<button class="btn btn-sm reveal-btn ${box.reveal ? "on" : ""}" title="Ảnh (vd. ảnh chụp tin nhắn) hiện dần từng dòng, mỗi dòng một câu đọc">${icon("layers")}Hiện từng dòng${box.reveal ? ` (${box.steps.length})` : ""}</button>` : ""}
            <label class="meme-pick">${icon("sparkles")}<select class="meme-sel box-meme" title="Meme hiện khi tới box này"></select></label>
            <span class="grow"></span>
            <span class="tiny muted">${hasPic ? `${box.image_urls.length} ảnh · ` : ""}Đã lọc URL & hashtag · <span class="mono count">${[...box.text].length} ký tự</span></span>
          </div>
          ${box.reveal ? stepsHtml(box) : ""}
        </div>
      </div>`;
    }).join("");
    $$(".box", list).forEach((el) => bindBox(el));
  }

  function bindBox(el) {
    const i = Number(el.dataset.i);
    const box = boxes[i];
    fillThumb(el, box);
    const ta = $("textarea", el);
    autoGrow(ta);
    el.addEventListener("click", (e) => {
      if (e.target.closest(".box-ctl") || e.target.closest(".listen") || e.target.closest(".steps")) return;
      if (active === i && activeStep !== null && !e.target.closest("textarea")) return;
      setActive(i, null);
    });
    $(".sel", el).addEventListener("change", (e) => {
      box.selected = e.target.checked;
      el.classList.toggle("off", !box.selected);
      updateSelCount();
    });
    $(".up", el).addEventListener("click", () => move(i, -1));
    $(".down", el).addEventListener("click", () => move(i, 1));
    $(".listen", el).addEventListener("click", (e) =>
      playTts(e.currentTarget, { text: box.text, voice: voiceForBox(box), kind: box.kind })
    );
    let t = null;
    ta.addEventListener("input", () => {
      box.text = ta.value;
      autoGrow(ta);
      $(".count", el).textContent = [...box.text].length + " ký tự";
      clearTimeout(t);
      t = setTimeout(() => { fillThumb(el, box); if (i === active) renderPreview(); }, 250);
    });
    ta.addEventListener("focus", () => setActive(i, null));
    const boxMeme = $(".box-meme", el);
    fillMemeSelect(boxMeme, box.meme);
    boxMeme.addEventListener("change", () => {
      box.meme = boxMeme.value || null;
      boxMeme.classList.toggle("on", !!box.meme);
      setActive(i, null, true);
    });
    const revealBtn = $(".reveal-btn", el);
    if (revealBtn) revealBtn.addEventListener("click", async () => {
      if (!box.reveal && !box.steps.length) {
        revealBtn.disabled = true;
        revealBtn.innerHTML = icon("loader", "spin") + "Đang tách & đọc chữ...";
        try {
          const data = await api("/api/lines", { box_id: box.id, read: true });
          box.steps = data.steps;
        } catch (e) { revealBtn.disabled = false; renderBoxes(); return fail(e); }
      }
      box.reveal = !box.reveal;
      activeStep = null;
      active = i;
      renderBoxes();
      renderPreview();
    });
    if (box.reveal) bindSteps(el, box, i);
  }

  function rerenderBox() {
    const scroll = $("#boxList").scrollTop; // keep the list where it was
    renderBoxes();
    $("#boxList").scrollTop = scroll;
  }

  function bindSteps(el, box, i) {
    const pic = $(".steps-pic", el);
    const img = $("img", pic);
    const sorted = () => box.steps.sort((a, b) => a.y - b.y);
    pic.addEventListener("click", (e) => {
      if (e.target.closest(".cut")) return;
      const r = img.getBoundingClientRect();
      const y = Math.min(0.999, Math.max(0.01, (e.clientY - r.top) / r.height));
      box.steps.push({ y: Math.round(y * 10000) / 10000, text: "", user: "", side: "center", meme: null });
      sorted();
      activeStep = box.steps.findIndex((s) => Math.abs(s.y - y) < 1e-3);
      rerenderBox(i);
      renderPreview();
    });
    $$(".cut", pic).forEach((cut) => {
      cut.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        const j = Number(cut.dataset.j);
        const step = box.steps[j];
        cut.setPointerCapture(e.pointerId);
        const moveTo = (ev) => {
          const r = img.getBoundingClientRect();
          step.y = Math.round(Math.min(1, Math.max(0.01, (ev.clientY - r.top) / r.height)) * 10000) / 10000;
          cut.style.top = step.y * 100 + "%";
          activeStep = j;
          renderPreview();
        };
        const up = () => {
          cut.removeEventListener("pointermove", moveTo);
          cut.removeEventListener("pointerup", up);
          sorted();
          activeStep = box.steps.indexOf(step);
          rerenderBox(i);
          renderPreview();
        };
        cut.addEventListener("pointermove", moveTo);
        cut.addEventListener("pointerup", up);
      });
    });
    $$(".step-row", el).forEach((row) => {
      const j = Number(row.dataset.j);
      const step = box.steps[j];
      const input = $(".step-text", row);
      input.addEventListener("focus", () => setActive(i, j));
      input.addEventListener("input", () => { step.text = input.value; });
      const user = $(".step-user", row);
      user.addEventListener("focus", () => setActive(i, j));
      user.addEventListener("input", () => { step.user = user.value.trim(); });
      $(".side-btn", row).addEventListener("click", () => {
        const order = ["left", "center", "right"];
        step.side = order[(order.indexOf(step.side || "center") + 1) % 3];
        $(".side-btn", row).innerHTML = SIDE_ICON[step.side];
      });
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          const next = $(`.step-row[data-j="${j + 1}"] .step-text`, el);
          if (next) next.focus();
        }
      });
      const sel = $(".meme-sel", row);
      fillMemeSelect(sel, step.meme);
      sel.addEventListener("change", () => {
        step.meme = sel.value || null;
        sel.classList.toggle("on", !!step.meme);
        setActive(i, j, true);
      });
      $(".step-del", row).addEventListener("click", () => {
        box.steps.splice(j, 1);
        if (!box.steps.length) box.reveal = false;
        activeStep = null;
        rerenderBox(i);
        renderPreview();
      });
    });
    const runOcr = async (btn, body, done) => {
      const label = btn.innerHTML;
      btn.disabled = true;
      btn.innerHTML = icon("loader", "spin") + "Đang đọc chữ...";
      try {
        const data = await api("/api/lines", { box_id: box.id, ...body });
        done(data.steps);
        activeStep = null;
        rerenderBox(i);
        renderPreview();
      } catch (e) { fail(e); btn.disabled = false; btn.innerHTML = label; }
    };
    $(".steps-auto", el).addEventListener("click", (e) => runOcr(e.currentTarget, { read: true }, (steps) => {
      box.steps = steps;
      toast(`Đã tách ${steps.length} dòng và đọc chữ.`);
    }));
    $(".steps-read", el).addEventListener("click", (e) => runOcr(e.currentTarget, { read: true, cuts: box.steps.map((s) => s.y) }, (steps) => {
      box.steps = steps.map((s, j) => ({ ...s, meme: (box.steps[j] || {}).meme || null }));
      toast("Đã đọc lại chữ cho các dòng.");
    }));
    $(".steps-add", el).addEventListener("click", () => {
      // A new cut halfway between the last two cuts (or at the middle).
      const ys = box.steps.map((s) => s.y);
      const prev = ys.length > 1 ? ys[ys.length - 2] : 0;
      const y = ys.length ? (prev + ys[ys.length - 1]) / 2 : 0.5;
      box.steps.push({ y: Math.round(y * 10000) / 10000, text: "", user: "", side: "center", meme: null });
      sorted();
      rerenderBox(i);
      renderPreview();
    });
  }

  function autoGrow(ta) {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight + 2, 220) + "px";
  }

  function updateSelCount() {
    const n = boxes.filter((b) => b.selected).length;
    $("#selCount").textContent = `${n}/${boxes.length} chọn`;
  }

  function setActive(i, step, force) {
    if (i < 0 || i >= boxes.length) return;
    step = step === undefined ? null : step;
    if (active === i && activeStep === step && !force) return;
    active = i;
    activeStep = step;
    $$(".box").forEach((el) => {
      const on = Number(el.dataset.i) === i;
      el.classList.toggle("active", on);
      const badge = $(".viewing", el);
      if (on && !badge) $(".likes", el).insertAdjacentHTML("afterend", '<span class="viewing">Đang xem trên 9:16</span>');
      if (!on && badge) badge.remove();
      $$(".step-row", el).forEach((r) => r.classList.toggle("on", on && Number(r.dataset.j) === step));
    });
    showPreviewMode("layout");
    renderPreview();
    const el = $(`.box[data-i="${i}"]`);
    if (el && !el.contains(document.activeElement)) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function move(i, delta) {
    const j = i + delta;
    if (j < 0 || j >= boxes.length) return;
    [boxes[i], boxes[j]] = [boxes[j], boxes[i]];
    if (active === i) active = j;
    else if (active === j) active = i;
    renderBoxes();
    renderPreview();
  }

  // Memes per box: random ~N% of the boxes (or a random line of a line-by-line box).
  function randomMemes() {
    if (!memes.length) return toast("Thư mục meme trống: thêm meme vào thư mục meme (hoặc đồng bộ Nextcloud).", true);
    const pct = cfg.meme_auto_percent || 35;
    let n = 0;
    boxes.forEach((b) => {
      b.meme = null;
      b.steps.forEach((s) => (s.meme = null));
      if (Math.random() * 100 >= pct) return;
      if (b.reveal && b.steps.length) b.steps[Math.floor(Math.random() * b.steps.length)].meme = "random";
      else b.meme = "random";
      n++;
    });
    renderBoxes();
    renderPreview();
    toast(`Đã gắn meme ngẫu nhiên cho ${n}/${boxes.length} box.`);
  }
  function clearMemes() {
    boxes.forEach((b) => { b.meme = null; b.steps.forEach((s) => (s.meme = null)); });
    renderBoxes();
    renderPreview();
  }

  // ---------------------------------------------------------------- preview
  let bgUrl = null;
  async function refreshBackground() {
    try {
      const data = await api("/api/preview/background");
      if (data.url !== bgUrl) {
        bgUrl = data.url;
        const v = $("#pvBg");
        v.src = data.url;
        v.play().catch(() => {});
      }
    } catch (e) { /* preview only */ }
  }

  let shownMeme = null; // {key, url}
  const randomPick = {}; // stable random meme per box/line while previewing
  function previewMemeFor(box, step) {
    const choice = step !== null && box.reveal ? (box.steps[step] || {}).meme : box.meme;
    if (!choice || !memes.length) return null;
    if (choice === "random") {
      const key = box.id + ":" + step;
      if (!randomPick[key]) randomPick[key] = memes[Math.floor(Math.random() * memes.length)];
      return randomPick[key];
    }
    return memes.find((m) => m.name === choice) || null;
  }
  function renderPreview() {
    const phone = $("#phone");
    const fw = phone.clientWidth;
    if (!fw) return;
    const s = fw / W;
    const memeEl = $("#pvMeme");
    const memeWindow = cfg.layout === "card_meme";
    const holder = $("#pvCard");
    holder.innerHTML = "";
    const box = boxes[active];
    $("#pvEmpty").hidden = !!box;
    const stepLabel = box && box.reveal && activeStep !== null ? ` · dòng ${activeStep + 1}/${box.steps.length}` : "";
    $("#pvIndex").textContent = boxes.length ? `Box #${active} (${active + 1}/${boxes.length})${stepLabel}` : "Box #0 (0/0)";
    if (!box) { memeEl.style.display = "none"; return; }
    const reveal = box.reveal && box.steps.length;
    const frac = reveal ? (activeStep !== null ? box.steps[activeStep].y : 1) : null;
    const last = !reveal || activeStep === null || activeStep === box.steps.length - 1;
    const card = cardElement(box, 480, reveal ? { reveal: frac, showFooter: last } : {});
    holder.appendChild(card);
    holder.style.width = "480px";
    // A line-by-line card keeps the top of its full size: it grows downwards.
    let full = null;
    if (reveal) {
      full = cardElement(box, 480, { reveal: box.steps[box.steps.length - 1].y });
      full.style.position = "absolute";
      full.style.visibility = "hidden";
      full.style.left = "-9999px";
      holder.appendChild(full);
    }
    const top = memeWindow ? 110 : 0;
    const bottom = memeWindow ? MEME.y - 30 : H;
    const place = () => {
      if (full) applyReveal(card);
      const h = card.offsetHeight || 300;
      const hFull = full ? full.offsetHeight || h : h;
      let k = (fw * cfg.card_width) / 100 / 480;
      const maxH = (memeWindow ? bottom - top : H * 0.76) * s;
      if (hFull * k > maxH) k = maxH / hFull;
      const left = (fw - 480 * k) / 2;
      const y = ((top + bottom) / 2) * s - (hFull * k) / 2;
      holder.style.transform = `translate(${left}px, ${y}px) scale(${k})`;
      placeMeme(y, y + h * k);
    };
    const meme = previewMemeFor(box, reveal ? activeStep : null);
    const placeMeme = (cardTop, cardBottom) => {
      if (!meme) { memeEl.style.display = "none"; return; }
      memeEl.style.display = "block";
      memeEl.className = "pv-meme" + (memeWindow ? "" : " sticker");
      if (memeWindow) {
        Object.assign(memeEl.style, {
          left: MEME.x * s + "px", top: MEME.y * s + "px", width: MEME.w * s + "px",
          height: MEME.h * s + "px", borderRadius: MEME.r * s + "px",
        });
      } else {
        const size = 560 * s;
        const left = Math.min(fw - size - 40 * s, fw * 0.66 - size / 2);
        const y = Math.max(cardTop + 60 * s, Math.min(fw * 16 / 9 - size - 120 * s, cardBottom - size * 0.55));
        Object.assign(memeEl.style, { left: left + "px", top: y + "px", width: size + "px", height: size + "px", borderRadius: "0" });
      }
      if (!shownMeme || shownMeme.url !== meme.url) {
        shownMeme = meme;
        memeEl.innerHTML = meme.kind === "video"
          ? `<video src="${meme.url}" muted loop autoplay playsinline></video>`
          : `<img src="${meme.url}">`;
      }
    };
    place();
    holder.querySelectorAll("img").forEach((img) => img.complete || img.addEventListener("load", place));
  }

  function showPreviewMode(mode) {
    previewMode = mode;
    $$("#previewMode button").forEach((b) => b.classList.toggle("active", b.dataset.value === mode));
    $("#phoneLayout").hidden = mode !== "layout";
    $("#phoneResult").hidden = mode !== "result";
    $("#resultInfo").hidden = mode !== "result" || !lastResult;
    if (mode === "layout") { $("#pvResult").pause(); renderPreview(); }
  }

  function setResult(result, play) {
    lastResult = result;
    $("#resultDot").hidden = !result;
    const v = $("#pvResult");
    $("#pvResultEmpty").hidden = !!result;
    if (!result) return;
    if (v.getAttribute("src") !== result.video_url) v.src = result.video_url;
    $("#resultInfo").innerHTML = `<b>${esc(result.name || "")}</b><br>${result.seconds ? result.seconds + " giây" : ""}${result.elapsed ? ` · render ${result.elapsed}s` : ""}
      ${result.warnings && result.warnings.length ? `<br><span style="color:#fcd34d">${result.warnings.map(esc).join("<br>")}</span>` : ""}
      <br><a href="#" id="revealResult">Mở vị trí file</a>
      <button class="btn btn-primary btn-sm full-w mt" id="postResult">${icon("send")}Đăng lên MXH</button>`;
    $("#revealResult").onclick = (e) => { e.preventDefault(); api("/api/open", { target: result.path }).catch(fail); };
    $("#postResult").onclick = () => openPost(result);
    showPreviewMode("result");
    if (play) v.play().catch(() => {});
  }

  // ---------------------------------------------------------------- batch
  const STATUS = {
    waiting: ["clock", "Chờ xử lý"], scan: ["loader", "Đang quét bài"], tts: ["loader", "Đang tạo TTS"],
    render: ["loader", "Đang render"], done: ["check", "Thành công"], error: ["x", "Lỗi"], stopped: ["x", "Đã dừng"],
  };
  function shortLink(url) {
    try {
      const parts = new URL(url).pathname.split("/").filter(Boolean);
      return parts.slice(-2).join("/");
    } catch (_) { return url; }
  }
  function renderBatch() {
    const body = $("#batchBody");
    $("#batchEmpty").hidden = batchItems.length > 0;
    $("#batchTotal").hidden = !batchItems.length;
    $("#batchTotal").textContent = batchItems.length;
    $("#batchVideos").textContent = `${batchItems.length} video`;
    const run = batchItems.filter((i) => ["scan", "tts", "render"].includes(i.status)).length;
    const ok = batchItems.filter((i) => i.status === "done").length;
    const bad = batchItems.filter((i) => i.status === "error").length;
    $("#batchChips").innerHTML =
      (run ? `<span class="mini-chip run">${icon("loader", "spin")}${run} đang chạy</span>` : "") +
      (ok ? `<span class="mini-chip ok">${icon("check")}${ok} thành công</span>` : "") +
      (bad ? `<span class="mini-chip bad">${icon("x")}${bad} lỗi</span>` : "");
    body.innerHTML = batchItems.map((item) => {
      const [ic, label] = STATUS[item.status] || STATUS.waiting;
      const spinning = ["scan", "tts", "render"].includes(item.status);
      return `<tr class="${spinning ? "running" : ""}">
        <td>${item.id}</td>
        <td><div class="linkcell">${esc(shortLink(item.url))}
          <button data-copy="${esc(item.url)}" title="Copy link">${icon("copy")}</button>
          <a href="${esc(item.url)}" target="_blank" rel="noreferrer" title="Mở link">${icon("external")}</a></div></td>
        <td><span class="status-pill ${item.status}">${icon(ic, spinning ? "spin" : "")}${label}</span></td>
        <td class="detail ${item.status}">${esc(item.detail)}</td>
        <td class="right">${item.status === "done" ? `<div class="row gap-s" style="justify-content:flex-end">
          <button class="btn btn-primary btn-sm" data-view="${item.id}">${icon("play")}Xem</button>
          <button class="btn btn-secondary btn-sm" data-post="${item.id}">${icon("send")}Đăng</button>
          <button class="icon-btn" data-reveal="${item.id}" title="Mở vị trí file">${icon("folder")}</button></div>` : ""}</td>
      </tr>`;
    }).join("");
    $$("[data-copy]", body).forEach((b) => b.onclick = () => navigator.clipboard.writeText(b.dataset.copy).then(() => toast("Đã copy link")));
    $$("[data-view]", body).forEach((b) => b.onclick = () => {
      const item = batchItems.find((i) => String(i.id) === b.dataset.view);
      setResult(batchResult(item), true);
    });
    $$("[data-post]", body).forEach((b) => b.onclick = () => {
      openPost(batchResult(batchItems.find((i) => String(i.id) === b.dataset.post)));
    });
    $$("[data-reveal]", body).forEach((b) => b.onclick = () => {
      const item = batchItems.find((i) => String(i.id) === b.dataset.reveal);
      api("/api/open", { target: item.video_path }).catch(fail);
    });
  }

  function batchResult(item) {
    return { video_url: item.video_url, path: item.video_path, name: item.video_path.split(/[\\/]/).pop(), seconds: item.seconds, elapsed: item.elapsed, warnings: item.warnings, title: item.title, caption: item.caption };
  }

  // ---------------------------------------------------------------- social posting
  let social = { platforms: [], posts: [] };
  const POST_STATUS = { queued: ["clock", "Chờ đăng"], running: ["loader", "Đang đăng"], done: ["check", "Xong"], error: ["x", "Lỗi"] };
  const SOC_COLOR = { tiktok: "#ff2d55", youtube: "#ff0033", facebook: "#1877f2", instagram: "#d62976", threads: "#94a3b8" };
  const platformName = (id) => (social.platforms.find((p) => p.id === id) || { name: id }).name;

  function renderSocial(state) {
    if (state) social = state;
    const targets = cfg.social_targets || [];
    const list = $("#socList");
    const loginOpen = social.login_open;
    list.innerHTML = social.platforms.map((p) => {
      const note = p.mode === "api" ? (p.connected ? `API · ${esc(p.account || "")}` : "API · chưa kết nối") : (p.connected ? "Đã đăng nhập" : "Chưa đăng nhập");
      const opening = loginOpen === p.id;
      return `<div class="soc-row${p.connected ? " on" : ""}">
        <label class="check nomb"><input type="checkbox" data-target="${p.id}" ${targets.includes(p.id) ? "checked" : ""}>
          <i class="soc-dot" style="background:${SOC_COLOR[p.id]}"></i><b>${esc(p.name)}</b></label>
        <span class="tiny ${p.connected ? "ok" : "muted"}">${opening ? "Đang mở cửa sổ..." : note}</span>
        <button class="btn btn-ghost btn-sm" data-soc="${p.id}" ${loginOpen ? "disabled" : ""}>${p.connected ? "Ngắt" : "Kết nối"}</button>
      </div>`;
    }).join("");
    const on = social.platforms.filter((p) => p.connected).length;
    const badge = $("#socBadge");
    badge.textContent = `${on}/${social.platforms.length} kết nối`;
    badge.className = "mini-chip" + (on ? " ok" : "");
    $$("[data-target]", list).forEach((c) => (c.onchange = () => {
      const set = new Set(cfg.social_targets || []);
      if (c.checked) set.add(c.dataset.target); else set.delete(c.dataset.target);
      setSetting("social_targets", [...set], true);
    }));
    $$("[data-soc]", list).forEach((b) => (b.onclick = async () => {
      await flush();
      const p = social.platforms.find((x) => x.id === b.dataset.soc);
      try {
        if (p.connected) {
          if (!confirm(`Ngắt kết nối ${p.name}? (xoá phiên đăng nhập đã lưu trên máy này)`)) return;
          await api("/api/social/disconnect", { platform: p.id });
        } else {
          const data = await api("/api/social/connect", { platform: p.id });
          toast(data.auth_url ? "Đã mở trang Google: chọn kênh rồi bấm Cho phép." : `Đăng nhập ${p.name} trong cửa sổ vừa mở, xong thì đóng cửa sổ.`);
        }
      } catch (e) { fail(e); }
    }));
    renderPosts();
  }

  function renderPosts() {
    const posts = social.posts || [];
    const body = $("#postBody");
    $("#postEmpty").hidden = posts.length > 0;
    const active = posts.filter((p) => p.status === "queued" || p.status === "running").length;
    $("#postTotal").hidden = !active;
    $("#postTotal").textContent = active;
    $("#postCount").textContent = `${posts.length} lượt`;
    body.innerHTML = posts.map((p) => {
      const [ic, label] = POST_STATUS[p.status] || POST_STATUS.queued;
      const spin = p.status === "running";
      const when = new Date(p.created * 1000).toLocaleString("vi-VN", { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit" });
      const cls = p.status === "done" ? "done" : p.status === "error" ? "error" : spin ? "render" : "waiting";
      return `<tr class="${spin ? "running" : ""}">
        <td class="nowrap">${esc(when)}</td>
        <td><div class="linkcell" title="${esc(p.video)}">${esc(p.video.split(/[\\/]/).pop())}</div></td>
        <td class="nowrap"><i class="soc-dot" style="background:${SOC_COLOR[p.platform]}"></i>${esc(platformName(p.platform))}${p.dry_run ? ' <span class="tiny muted">(thử)</span>' : ""}</td>
        <td><span class="status-pill ${cls}">${icon(ic, spin ? "spin" : "")}${label}</span></td>
        <td class="detail ${cls}">${esc(p.detail)}${p.url ? ` <a href="${esc(p.url)}" target="_blank" rel="noreferrer">Mở ${icon("external")}</a>` : ""}</td>
      </tr>`;
    }).join("");
  }

  let postTarget = null;
  function openPost(result) {
    if (!result || !result.path) return;
    postTarget = result;
    $("#postVideo").textContent = "Video: " + (result.name || result.path);
    const targets = cfg.social_targets || [];
    $("#postPlatforms").innerHTML = social.platforms.map((p) => `<label class="soc-chip${p.connected ? "" : " off"}" title="${p.connected ? "" : "Chưa kết nối"}">
      <input type="checkbox" value="${p.id}" ${targets.includes(p.id) ? "checked" : ""}><i class="soc-dot" style="background:${SOC_COLOR[p.id]}"></i>${esc(p.name)}${p.connected ? "" : " ⚠"}</label>`).join("");
    $("#postTitle").value = result.title || (result.name || "").replace(/\.mp4$/i, "");
    $("#postCaption").value = result.caption || cfg.social_hashtags || "";
    $("#postDry").checked = false;
    countPost();
    $("#postModal").hidden = false;
  }
  function countPost() {
    $("#postTitleCount").textContent = `${$("#postTitle").value.length}/100`;
    $("#postCaptionCount").textContent = `${$("#postCaption").value.length} ký tự`;
  }
  async function submitPost() {
    const platforms = $$("#postPlatforms input:checked").map((c) => c.value);
    if (!platforms.length) return toast("Hãy chọn ít nhất một nền tảng.", true);
    const missing = platforms.filter((id) => !(social.platforms.find((p) => p.id === id) || {}).connected);
    if (missing.length && !confirm(`Chưa kết nối: ${missing.map(platformName).join(", ")}. Vẫn thử đăng?`)) return;
    const dry = $("#postDry").checked;
    try {
      const data = await api("/api/social/post", { video: postTarget.path, platforms, title: $("#postTitle").value, caption: $("#postCaption").value, dry_run: dry });
      cfg.social_targets = platforms;
      $("#postModal").hidden = true;
      switchTab("posts");
      toast(`Đã xếp hàng ${data.count} lượt ${dry ? "chạy thử" : "đăng"}.`);
    } catch (e) { fail(e); }
  }

  function countLinks() {
    const text = $("#batchUrls").value;
    const links = new Set((text.match(/https?:\/\/[^\s<>"']+/g) || []).filter((u) => /threads\.(com|net)/i.test(u)));
    $("#batchCount").textContent = `Đã nhận diện: ${links.size} link Threads`;
    return links.size;
  }

  // ---------------------------------------------------------------- console & status
  let logCount = 0;
  function addLog(item) {
    const body = $("#logBody");
    const atBottom = body.scrollHeight - body.scrollTop - body.clientHeight < 40;
    const line = document.createElement("div");
    line.className = "logline";
    const tagClass = item.tag.split(" ")[0];
    line.innerHTML = `<span class="t">[${esc(item.time)}]</span><span class="lt ${esc(tagClass)}">${esc(item.tag)}</span><span class="m">${esc(item.message)}</span><span class="p">${item.percent != null ? item.percent + "%" : ""}</span>`;
    body.appendChild(line);
    while (body.children.length > 600) body.firstChild.remove();
    logCount++;
    $("#logCount").textContent = logCount;
    if (atBottom) body.scrollTop = body.scrollHeight;
  }

  function setStatus(message, percent, isBusy) {
    $("#statusText").textContent = message;
    $("#statusPct").textContent = percent != null && isBusy ? percent + "%" : "";
    if (percent != null) $("#progressBar").style.width = percent + "%";
    $("#statusIco").innerHTML = isBusy ? icon("loader", "spin") : '<i class="dot on"></i>';
  }

  function setBusy(isBusy, kind) {
    busy = isBusy;
    busyKind = isBusy ? kind : null;
    const btn = $("#btnRender");
    if (isBusy) {
      btn.className = "btn btn-danger btn-lg";
      btn.innerHTML = icon("stop") + "<span>Dừng tạo</span>";
    } else {
      btn.className = "btn btn-primary btn-lg";
      btn.innerHTML = icon("video") + "<span>2. Tạo video (Render MP4)</span>";
    }
    ["#btnScan", "#btnAuto", "#btnBatch"].forEach((s) => ($(s).disabled = isBusy));
    $("#btnScan").innerHTML = icon(isBusy && kind === "scan" ? "loader" : "search", isBusy && kind === "scan" ? "spin" : "") + "1. Quét bài viết";
    $("#btnAuto").innerHTML = (isBusy && kind === "auto" ? icon("loader", "spin") : `<span class="icw ic-yellow">${icon("zap")}</span>`) + (isBusy && kind === "auto" ? "Đang chạy..." : "Tự động A–Z");
    $("#btnBatch").innerHTML = icon(isBusy && kind === "batch" ? "loader" : "layers", isBusy && kind === "batch" ? "spin" : "") + (isBusy && kind === "batch" ? "Đang tạo hàng loạt..." : "Bắt đầu tạo hàng loạt");
    const st = $("#consoleState");
    st.className = "console-state" + (isBusy ? " busy" : "");
    st.innerHTML = '<i class="dot"></i>' + (isBusy ? "Đang xử lý..." : "Sẵn sàng");
    if (!isBusy) $("#statusIco").innerHTML = '<i class="dot on"></i>';
  }

  function setProfileChip(profile, loginOpen) {
    const chip = $("#chipProfile");
    chip.className = "chip" + (profile ? " ok" : "");
    chip.innerHTML = '<i class="dot"></i><span>' + (loginOpen ? "Đang mở Chrome đăng nhập..." : profile ? "Chrome Profile sẵn sàng" : "Chưa đăng nhập Chrome") + "</span>";
  }

  // ---------------------------------------------------------------- nextcloud
  let cloud = null;
  function renderCloud(status) {
    if (status) cloud = status;
    const c = cloud || {};
    const on = !!cfg.nc_enabled;
    const badge = $("#ncBadge");
    const chip = $("#chipCloud");
    chip.hidden = !on;
    let label = "Tắt", cls = "mini-chip";
    if (on && c.syncing) { label = "Đang đồng bộ"; cls += " run"; }
    else if (on && c.error) { label = "Lỗi"; cls += " bad"; }
    else if (on && c.configured) { label = c.last ? "Đã đồng bộ" : "Sẵn sàng"; cls += " ok"; }
    else if (on) { label = "Thiếu thông tin"; }
    badge.className = cls;
    badge.innerHTML = (c.syncing ? icon("loader", "spin") : "") + label;
    chip.className = "chip" + (on && c.configured && !c.error ? " ok" : on && c.error ? " bad" : "");
    chip.innerHTML = (c.syncing ? icon("loader", "spin") : icon("cloud")) + "Nextcloud";
    chip.title = c.error || (c.last ? "Đồng bộ lần cuối " + c.last : "");
    $("#ncPassword").placeholder = cfg.nc_has_password ? "•••••••• (đã lưu — nhập để thay)" : "Dán app password vào đây";
    const m = c.mirror || {};
    const r = c.remote;
    $("#ncStatus").innerHTML =
      (c.error ? `<div class="err">${esc(c.error)}</div>` : "") +
      `Trên máy (tải từ Nextcloud): <b>${m.backgrounds || 0}</b> nền · <b>${m.memes || 0}</b> meme · <b>${m.bgm || 0}</b> nhạc` +
      (r ? `<br>Trên Nextcloud: <b>${r.backgrounds || 0}</b> nền · <b>${r.memes || 0}</b> meme · <b>${r.bgm || 0}</b> nhạc` : "") +
      (c.syncing ? `<br><span class="ok">Đang đồng bộ... xem Console Log</span>` : c.last ? `<br>Đồng bộ lần cuối: ${esc(c.last)}` : "");
    $("#ncSync").disabled = !!c.syncing;
  }

  async function saveNcPassword() {
    const field = $("#ncPassword");
    const value = field.value.trim();
    if (!value) return false;
    try {
      cfg = await api("/api/settings", { nc_password: value });
      field.value = "";
      renderCloud();
      toast("Đã lưu app password trên máy này.");
      return true;
    } catch (e) { fail(e); return false; }
  }

  // ---------------------------------------------------------------- actions
  async function scan() {
    if (busy) return;
    const url = $("#url").value.trim();
    if (!url) return toast("Hãy dán link bài viết Threads.", true);
    await flush();
    api("/api/scan", { url }).catch(fail);
  }
  async function auto() {
    if (busy) return;
    const url = $("#url").value.trim();
    if (!url) return toast("Hãy dán link bài viết Threads.", true);
    await flush();
    api("/api/auto", { url }).catch(fail);
  }
  async function render() {
    if (busy) {
      api("/api/stop", {}).catch(fail);
      return;
    }
    if (!boxes.length) return toast("Chưa có box nào. Quét một bài viết trước.", true);
    if (!boxes.some((b) => b.selected)) return toast("Hãy tick chọn ít nhất 1 box.", true);
    await flush();
    api("/api/render", { boxes: boxes.map((b) => ({ id: b.id, text: b.text, selected: b.selected, reveal: !!b.reveal, steps: b.steps, meme: b.meme || null })) }).catch(fail);
  }
  async function startBatch() {
    if (busy) return;
    if (!countLinks()) return toast("Chưa có link Threads hợp lệ.", true);
    await flush();
    try {
      await api("/api/batch", { urls: $("#batchUrls").value });
      switchTab("batch");
    } catch (e) { fail(e); }
  }

  function switchTab(name) {
    $$(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
    $("#paneBoxes").classList.toggle("active", name === "boxes");
    $("#paneBatch").classList.toggle("active", name === "batch");
    $("#panePosts").classList.toggle("active", name === "posts");
  }

  // dictionary
  function dictRow(k, v) {
    const row = document.createElement("div");
    row.className = "dict-row";
    row.innerHTML = `<input type="text" class="k" placeholder="Từ gốc" value="${esc(k)}"><span>→</span><input type="text" class="v" placeholder="Đọc thành" value="${esc(v)}"><button class="icon-btn" title="Xoá">${icon("x")}</button>`;
    $("button", row).onclick = () => row.remove();
    return row;
  }
  function openDict() {
    const rows = $("#dictRows");
    rows.innerHTML = "";
    const entries = Object.entries(cfg.dictionary || {});
    (entries.length ? entries : [["", ""]]).forEach(([k, v]) => rows.appendChild(dictRow(k, v)));
    $("#dictModal").hidden = false;
  }

  async function refreshFolderInfo() {
    try {
      const info = await api("/api/folder-info");
      const nc = cfg.nc_enabled ? " (thư mục + Nextcloud)" : " trong thư mục";
      $("#bgFolderInfo").textContent = `${info.backgrounds} video${nc}`;
      $("#memeInfo").textContent = `${info.memes} clip meme`;
      $("#bgmInfo").textContent = `${info.bgm} bài nhạc${nc}`;
      renderCloud(info.cloud);
    } catch (_) { /* ignore */ }
  }

  function bindActions() {
    $("#btnScan").onclick = scan;
    $("#btnAuto").onclick = auto;
    $("#btnRender").onclick = render;
    $("#btnBatch").onclick = startBatch;
    $("#btnOutput").onclick = () => api("/api/open", { target: "output" }).catch(fail);
    $("#btnLogin").onclick = () => api("/api/login", {}).then(() => setProfileChip(S.profile, true)).catch(fail);
    $("#btnPaste").onclick = async () => {
      try {
        const text = await navigator.clipboard.readText();
        const ta = $("#batchUrls");
        ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + text.trim();
        setSetting("batch_urls", ta.value);
        countLinks();
      } catch (_) { toast("Không đọc được clipboard. Hãy dán bằng Ctrl+V.", true); }
    };
    $("#btnTheme").onclick = () => setSetting("card_theme", cfg.card_theme === "dark" ? "light" : "dark");
    $("#selAll").onclick = (e) => { e.preventDefault(); boxes.forEach((b) => (b.selected = true)); renderBoxes(); };
    $("#selNone").onclick = (e) => { e.preventDefault(); boxes.forEach((b) => (b.selected = false)); renderBoxes(); };
    $("#memeRandom").onclick = (e) => { e.preventDefault(); randomMemes(); };
    $("#memeClear").onclick = (e) => { e.preventDefault(); clearMemes(); };
    $$(".tab").forEach((t) => (t.onclick = () => switchTab(t.dataset.tab)));
    $$("#previewMode button").forEach((b) => (b.onclick = () => showPreviewMode(b.dataset.value)));
    $("#pvPrev").onclick = () => setActive(active - 1);
    $("#pvNext").onclick = () => setActive(active + 1);
    $("#btnClearLog").onclick = () => { $("#logBody").innerHTML = ""; logCount = 0; $("#logCount").textContent = 0; api("/api/log/clear", {}).catch(() => {}); };
    $("#btnToggleLog").onclick = () => {
      const c = $("#console");
      c.classList.toggle("collapsed");
      $("#btnToggleLog").innerHTML = icon(c.classList.contains("collapsed") ? "chevronUp" : "chevronDown");
      setTimeout(renderPreview, 50);
    };
    $$("[data-pick]").forEach((b) => (b.onclick = async () => {
      const key = b.dataset.pick;
      try {
        const data = await api("/api/pick", { kind: b.dataset.kind, filter: b.dataset.filter || "", initial: cfg[key] });
        if (data.path) setSetting(key, data.path, true);
      } catch (e) { fail(e); }
    }));
    $("#btnDict").onclick = openDict;
    $("#ncSavePass").onclick = saveNcPassword;
    $("#ncPassword").addEventListener("keydown", (e) => { if (e.key === "Enter") saveNcPassword(); });
    $("#ncHelp").onclick = (e) => {
      e.preventDefault();
      const base = (cfg.nc_url || "").replace(/\/+$/, "");
      if (base) window.open(base + "/settings/user/security", "_blank");
    };
    $("#ncCheck").onclick = async () => {
      await saveNcPassword();
      await flush();
      const b = $("#ncCheck");
      b.disabled = true;
      try {
        const data = await api("/api/cloud/check", {});
        toast("Kết nối Nextcloud OK: " + data.root);
        cloud = { ...(cloud || {}), error: null };
        renderCloud();
      } catch (e) { fail(e); }
      b.disabled = false;
    };
    $("#ncSync").onclick = async () => {
      await saveNcPassword();
      await flush();
      try { await api("/api/cloud/sync", {}); } catch (e) { fail(e); }
    };
    $("#socCheck").onclick = async () => {
      const b = $("#socCheck");
      b.disabled = true;
      try { renderSocial(await api("/api/social/check", {})); toast("Đã kiểm tra đăng nhập."); } catch (e) { fail(e); }
      b.disabled = false;
    };
    $("#ytHelp").onclick = (e) => { e.preventDefault(); window.open("https://console.cloud.google.com/apis/credentials", "_blank"); };
    $("#postClear").onclick = (e) => { e.preventDefault(); api("/api/social/clear", {}).catch(fail); };
    $("#postPick").onclick = async (e) => {
      e.preventDefault();
      try {
        const data = await api("/api/pick", { kind: "file", filter: "video", initial: cfg.output_dir });
        if (data.path) openPost({ path: data.path, name: data.path.split(/[\\/]/).pop() });
      } catch (err) { fail(err); }
    };
    $("#postGo").onclick = submitPost;
    $("#postTitle").oninput = countPost;
    $("#postCaption").oninput = countPost;
    $$("[data-close-post]").forEach((b) => (b.onclick = () => ($("#postModal").hidden = true)));
    $("#dictAdd").onclick = () => $("#dictRows").appendChild(dictRow("", ""));
    $$("[data-close]").forEach((b) => (b.onclick = () => ($("#dictModal").hidden = true)));
    $("#dictSave").onclick = () => {
      const dict = {};
      $$(".dict-row").forEach((r) => {
        const k = $(".k", r).value.trim(), v = $(".v", r).value.trim();
        if (k) dict[k] = v;
      });
      setSetting("dictionary", dict, true);
      $("#dictModal").hidden = true;
      toast(`Đã lưu ${Object.keys(dict).length} từ.`);
    };
    window.addEventListener("resize", () => { clearTimeout(window.__rz); window.__rz = setTimeout(renderPreview, 100); });
    window.addEventListener("beforeunload", () => { if (Object.keys(pending).length) navigator.sendBeacon("/api/settings", new Blob([JSON.stringify(pending)], { type: "application/json" })); });
    // Keyboard: Ctrl+Enter renders.
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey && e.key === "Enter") { e.preventDefault(); render(); }
    });
  }

  // ---------------------------------------------------------------- events
  function connectEvents() {
    const es = new EventSource("/api/events");
    es.onmessage = (msg) => {
      const ev = JSON.parse(msg.data);
      switch (ev.type) {
        case "log": addLog(ev); break;
        case "status": setStatus(ev.message, ev.percent, ev.busy); break;
        case "busy": setBusy(ev.busy, ev.kind); break;
        case "project": loadProject(ev.project); break;
        case "result": setResult(ev, true); toast("Đã xuất video MP4!"); break;
        case "batch": batchItems = ev.items; renderBatch(); break;
        case "profile": S.profile = ev.profile; setProfileChip(ev.profile, ev.login_open); break;
        case "cloud": renderCloud(ev); break;
        case "social": renderSocial(ev); break;
        case "folders": refreshFolderInfo(); refreshBackground(); loadMemes().then(renderPreview); break;
      }
    };
  }

  // ---------------------------------------------------------------- start
  async function start() {
    hydrateIcons();
    S = await api("/api/state");
    cfg = S.settings;
    $("#url").value = cfg.url || "";
    $("#batchUrls").value = cfg.batch_urls || "";
    countLinks();
    const ff = $("#chipFfmpeg");
    ff.className = "chip ok";
    ff.innerHTML = icon("film") + "FFmpeg";
    ff.title = S.ffmpeg;
    if (!S.nvenc) {
      const wrap = $("#nvencWrap");
      wrap.classList.add("disabled");
      wrap.title = "Không tìm thấy GPU NVIDIA: video được mã hoá bằng CPU (libx264).";
      $("input", wrap).disabled = true;
    }
    setProfileChip(S.profile, S.login_open);
    cloud = S.cloud;
    social = S.social;
    const lanLinks = S.lan || [];
    const lanChip = $("#chipLan");
    lanChip.hidden = !lanLinks.length;
    if (lanLinks.length) {
      lanChip.innerHTML = icon("link") + "Mở từ máy khác";
      lanChip.title = "Bấm để copy link (có mã truy cập) cho máy khác trong mạng:\n" + lanLinks.join("\n");
      lanChip.onclick = () => navigator.clipboard.writeText(lanLinks[0]).then(() => toast("Đã copy link: " + lanLinks[0].split("?")[0])).catch(() => prompt("Link cho máy khác:", lanLinks[0]));
    }
    $("#ocrInfo").textContent = S.ocr ? "đã cài" : "chưa cài VietOCR";
    buildVoices();
    buildPresets();
    bindSettings();
    bindActions();
    sync();
    hydrateIcons();
    setBusy(S.busy, S.busy_kind);
    if (S.project) loadProject(S.project); else renderBoxes();
    if (S.batch && S.batch.length) { batchItems = S.batch; renderBatch(); }
    renderSocial();
    if (S.result) {
      setResult(S.result, false);
      setStatus(`Video gần nhất: ${S.result.name}`, 100, false);
    }
    showPreviewMode("layout");
    refreshBackground();
    refreshFolderInfo();
    loadMemes().then(renderPreview);
    connectEvents();
    requestAnimationFrame(renderPreview);
  }

  start().catch((e) => {
    document.body.innerHTML = `<div style="padding:40px;color:#fca5a5">Không khởi động được giao diện: ${esc(e.message)}</div>`;
  });
})();
