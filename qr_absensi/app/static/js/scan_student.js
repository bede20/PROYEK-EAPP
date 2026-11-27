(function () {
  const result = document.getElementById("scan-result");
  const status = document.getElementById("scan-status");
  const manual = document.getElementById("manual-form");
  let busy = false, scanner = null;

  function show(ok, msg) {
    result.className = "scan-result show " + (ok ? "ok" : "err");
    result.textContent = msg;
  }

  async function submit(payload) {
    if (busy) return;
    busy = true;
    show(true, "Memproses…");
    const pos = await getPosition(4000);
    const r = await postJSON(window.SCAN_URL, { payload, lat: pos && pos.lat, lng: pos && pos.lng });
    if (r.body.ok) {
      show(true, r.body.message);
      stopScanner(scanner);
      setTimeout(() => (location.href = r.body.redirect), 1400);
    } else {
      show(false, r.body.message || "Gagal memproses absensi.");
      setTimeout(() => (busy = false), 2500);
    }
  }

  scanner = startScanner("reader", submit, status);
  manual.addEventListener("submit", (e) => {
    e.preventDefault();
    const v = manual.querySelector("input").value.trim();
    if (v) submit(v);
  });
})();
