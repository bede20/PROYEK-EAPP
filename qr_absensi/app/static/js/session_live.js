/* Halaman sesi dosen: QR bergulir, daftar hadir live, scanner kartu mahasiswa. */
(function () {
  const C = window.SESSION_CFG;
  const img = document.getElementById("qr-img"), frame = document.getElementById("qr-frame");
  const bar = document.getElementById("countdown"), barFill = bar && bar.firstElementChild;
  const urlEl = document.getElementById("qr-url"), closesEl = document.getElementById("closes-in");
  const presentEl = document.getElementById("present"), totalEl = document.getElementById("total");
  const feed = document.getElementById("feed-body");
  let remaining = 0, rotate = 30, fetching = false;

  const mmss = (s) => `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;

  async function refreshQR() {
    if (fetching) return; fetching = true;
    try {
      const d = await (await fetch(C.qrUrl)).json();
      if (!d.active) { location.reload(); return; }
      img.src = d.image; frame.classList.remove("stale");
      urlEl.textContent = d.url; remaining = d.expires_in; rotate = d.rotate;
      closesEl.textContent = mmss(Math.max(0, d.closes_in));
    } catch (e) { frame.classList.add("stale"); }
    fetching = false;
  }

  async function refreshLive() {
    try {
      const d = await (await fetch(C.liveUrl)).json();
      if (!d.active && C.wasActive) { location.reload(); return; }
      presentEl.textContent = d.present; totalEl.textContent = d.total;
      feed.innerHTML = d.rows.length ? d.rows.map((r) =>
        `<tr><td>${r.time}</td><td>${esc(r.name)}<div class="muted small">${esc(r.nim)}</div></td>` +
        `<td><span class="pill s-${r.status}">${esc(r.status_label)}</span></td><td class="small muted">${esc(r.method)}</td></tr>`
      ).join("") : `<tr><td colspan="4" class="muted center">Belum ada yang absen.</td></tr>`;
    } catch (e) {}
  }
  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  if (C.wasActive) {
    refreshQR();
    setInterval(() => {
      remaining -= 1;
      if (barFill) { barFill.style.width = Math.max(0, remaining / rotate * 100) + "%"; bar.classList.toggle("late", remaining <= 5); }
      if (remaining <= 0) refreshQR();
    }, 1000);
    setInterval(refreshLive, 3000);
  }
  refreshLive();

  /* scanner kartu mahasiswa */
  const panel = document.getElementById("card-scan"), toggle = document.getElementById("card-scan-toggle");
  const res = document.getElementById("card-result"), st = document.getElementById("card-status");
  let scanner = null, last = "", lastAt = 0;
  if (toggle) toggle.addEventListener("click", () => {
    if (scanner) { stopScanner(scanner); scanner = null; panel.hidden = true; toggle.textContent = "Buka scanner kartu"; return; }
    panel.hidden = false; toggle.textContent = "Tutup scanner kartu";
    scanner = startScanner("card-reader", async (text) => {
      if (text === last && Date.now() - lastAt < 4000) return;
      last = text; lastAt = Date.now();
      const r = await postJSON(C.cardUrl, { payload: text });
      res.className = "scan-result show " + (r.body.ok ? "ok" : "err");
      res.textContent = r.body.message || "Gagal.";
      refreshLive();
    }, st);
  });
})();
