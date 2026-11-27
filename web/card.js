// Draws a post / comment card. Used by the UI preview and by the video renderer.
(function () {
  const ICONS = {
    heart:
      '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.8 4.5c2.1 0 3.6 1.1 5.2 3 1.6-1.9 3.1-3 5.2-3 3.8 0 5.9 3.9 4.4 7.3C19.5 16.4 12 21 12 21z"/></svg>',
    comment:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.2A8 8 0 1 1 20 12z"/></svg>',
    repost:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M17 2l3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12"/><path d="M7 22l-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/></svg>',
    share:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M22 3L9.5 10.5"/><path d="M22 3l-7 18-5.5-10.5L2 8z"/></svg>',
    at:
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><circle cx="12" cy="12" r="4"/><path d="M16 8v5a3 3 0 0 0 6 0v-1a10 10 0 1 0-4 8"/></svg>',
  };

  function fmt(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return (n / 1e6).toFixed(n >= 1e7 ? 0 : 1).replace(/\.0$/, "") + "M";
    if (n >= 1e3) return (n / 1e3).toFixed(n >= 1e4 ? 1 : 1).replace(/\.0$/, "") + "K";
    return String(n);
  }

  function el(tag, cls, html) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (html != null) node.innerHTML = html;
    return node;
  }

  function renderCard(box, opts) {
    opts = opts || {};
    const card = el("div", "tcard" + (opts.theme === "dark" ? " dark" : ""));
    if (opts.width) card.style.width = opts.width + "px";

    const head = el("div", "tcard-head");
    if (box.avatar_url) {
      const img = el("img", "tcard-avatar");
      img.src = box.avatar_url;
      head.appendChild(img);
    } else {
      const letter = el("div", "tcard-avatar letter");
      letter.textContent = (box.author || "?").replace(/^@/, "").charAt(0).toUpperCase();
      head.appendChild(letter);
    }
    const who = el("div", "tcard-who");
    const name = el("div", "tcard-name");
    name.textContent = box.author || "threads.user";
    const date = el("div", "tcard-date");
    date.textContent = box.date || "";
    who.append(name, date);
    head.appendChild(who);
    head.appendChild(el("div", "tcard-brand", ICONS.at + "<span>threads</span>"));
    card.appendChild(head);

    const text = el("div", "tcard-text");
    text.textContent = box.text || "";
    card.appendChild(text);

    // Line by line: opts.reveal / box.reveal_frac (0-1) uncovers the picture from the top.
    const reveal = opts.reveal != null ? opts.reveal : box.reveal_frac;
    const images = box.image_urls || [];
    if (images.length && opts.images !== false) {
      const media = el("div", "tcard-media n" + Math.min(images.length, 4));
      images.slice(0, 4).forEach((src) => {
        const img = el("img");
        img.src = src;
        media.appendChild(img);
      });
      if (reveal != null) {
        card.classList.add("revealing");
        const wrap = el("div", "tcard-reveal");
        wrap.dataset.frac = String(reveal);
        if (reveal <= 0) wrap.style.display = "none";
        wrap.appendChild(media);
        card.appendChild(wrap);
        const update = () => applyReveal(card);
        media.querySelectorAll("img").forEach((img) => img.addEventListener("load", update));
        requestAnimationFrame(update);
      } else {
        card.appendChild(media);
      }
    }

    const foot = el("div", "tcard-foot");
    foot.innerHTML =
      `<span class="heart">${ICONS.heart}${fmt(box.likes)}</span>` +
      `<span>${ICONS.comment}${fmt(box.replies)}</span>` +
      `<span>${ICONS.repost}${fmt(box.reposts)}</span>` +
      `<span>${ICONS.share}</span>`;
    if (!(reveal != null && box.show_footer === false)) card.appendChild(foot);
    return card;
  }

  function applyReveal(card) {
    const wrap = card.querySelector(".tcard-reveal");
    if (!wrap) return;
    const media = wrap.firstElementChild;
    const full = media ? media.offsetHeight : 0;
    if (full) wrap.style.height = Math.round(full * Number(wrap.dataset.frac || 1)) + "px";
  }

  // Renderer entry point: draw one card into #root and wait for its pictures.
  async function drawCard(box, opts) {
    const root = document.getElementById("root");
    root.innerHTML = "";
    const card = renderCard(box, opts);
    root.appendChild(card);
    await Promise.all(
      [...card.querySelectorAll("img")].map(
        (img) =>
          img.complete
            ? Promise.resolve()
            : new Promise((ok) => {
                img.onload = img.onerror = ok;
              })
      )
    );
    if (document.fonts && document.fonts.ready) await document.fonts.ready;
    applyReveal(card);
    return true;
  }

  window.renderCard = renderCard;
  window.drawCard = drawCard;
  window.applyReveal = applyReveal;
  window.formatCount = fmt;
})();
